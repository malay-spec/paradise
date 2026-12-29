/**
 * BankNifty AlgoEdge Terminal - Option Chain & Black-Scholes Greeks Engine
 */

class OptionChainEngine {
  constructor() {
    this.riskFreeRate = 0.065; // 6.5% RBI repo discount rate
    this.expiryDays = 5.0;
    this.strikesRange = 15; // +/- 15 strikes (31 total strikes)
    this.persistentOICache = new Map();
    this.lastOIUpdateTime = 0;
    this._isFetchingChain = false;
    this._lastChainFetchTime = 0;
  }

  fetchLiveOptionChain(force = false) {
    const appState = window.appState;
    if (!appState) return;
    const now = Date.now();
    if (this._isFetchingChain) return;
    if (!force && now - this._lastChainFetchTime < 4500) return;

    const expKey = (appState.selectedExpiry && appState.selectedExpiry.key) ? appState.selectedExpiry.key : '';
    const hostname = (typeof window !== 'undefined' && window.location && window.location.hostname) ? window.location.hostname : '';
    if (hostname.includes('github.io')) return;

    this._isFetchingChain = true;
    this._lastChainFetchTime = now;

    const origin = (typeof window !== 'undefined' && window.location && window.location.origin) ? window.location.origin : '';
    const q = expKey ? `?expiry=${encodeURIComponent(expKey)}` : '';
    const urls = [`/api/option-chain${q}`];
    if (origin !== 'http://localhost:8080') urls.push(`http://localhost:8080/api/option-chain${q}`);
    if (origin !== 'http://127.0.0.1:8080') urls.push(`http://127.0.0.1:8080/api/option-chain${q}`);

    const tryNext = (idx = 0) => {
      if (idx >= urls.length) return Promise.reject(new Error('Option chain API unavailable'));
      const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
      const timer = controller ? setTimeout(() => controller.abort(), 6000) : null;
      return fetch(urls[idx], { cache: 'no-store', signal: controller ? controller.signal : undefined })
        .then(res => {
          if (timer) clearTimeout(timer);
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json();
        })
        .catch(err => {
          if (timer) clearTimeout(timer);
          if (idx + 1 < urls.length) return tryNext(idx + 1);
          throw err;
        });
    };

    tryNext(0)
      .then(data => {
        if (data && data.strikes && Object.keys(data.strikes).length > 0) {
          const expiriesChanged = appState.syncLiveOptionChain(data);
          if (expiriesChanged && window.app && typeof window.app.populateExpiryDropdowns === 'function') {
            window.app.populateExpiryDropdowns();
          }
          this.renderTable('option-chain-body');
        }
      })
      .catch(() => {
        // Fallback quietly to calibrated Black-76 quant model
      })
      .finally(() => {
        this._isFetchingChain = false;
      });
  }

  getOrCreateStrikeOI(strike, atmStrike) {
    const currentExpiry = (window.appState && window.appState.selectedExpiry) ? window.appState.selectedExpiry : { key: 'DEFAULT', label: 'Monthly' };
    const currentExpiryKey = currentExpiry.key || 'DEFAULT';
    const cacheKey = `${currentExpiryKey}_ATM_${atmStrike}_${strike}`;

    if (this.lastExpiryKey !== currentExpiryKey || this.lastAtmStrike !== atmStrike) {
      this.persistentOICache.clear();
      this.lastExpiryKey = currentExpiryKey;
      this.lastAtmStrike = atmStrike;
    }

    const cached = this.persistentOICache.get(cacheKey);
    if (cached) {
      // Simulate real-time dynamic OI shifts on every market tick (every 3 seconds)
      const now = Date.now();
      if (!cached.lastTickTime || now - cached.lastTickTime > 3000) {
        cached.lastTickTime = now;
        // Institutional flow micro-fluctuation per strike
        const callDeltaFlux = Math.round((Math.random() - 0.48) * 4500);
        const putDeltaFlux = Math.round((Math.random() - 0.48) * 4500);
        cached.callOI = Math.max(50000, cached.callOI + callDeltaFlux);
        cached.putOI = Math.max(50000, cached.putOI + putDeltaFlux);
        cached.callChgOI += callDeltaFlux;
        cached.putChgOI += putDeltaFlux;
        const cBase = Math.max(50000, cached.callOI - cached.callChgOI);
        const pBase = Math.max(50000, cached.putOI - cached.putChgOI);
        cached.callOIChgPct = parseFloat(((cached.callChgOI / cBase) * 100).toFixed(2));
        cached.putOIChgPct = parseFloat(((cached.putChgOI / pBase) * 100).toFixed(2));
      }
      return cached;
    }

    // Expiry specific hash for distinct deterministic distributions per expiry
    let expHash = 0;
    for (let c = 0; c < currentExpiryKey.length; c++) {
      expHash = (expHash * 31 + currentExpiryKey.charCodeAt(c)) & 0xffffff;
    }

    const offset = (strike - atmStrike) / 100.0;
    
    // Realistic Broad Institutional distribution (Lorentzian wide-tail curve + Gaussian core)
    // Peak Call writing above ATM (resistance defense at +150 to +300 pts)
    // Peak Put writing below ATM (support floor defense at -150 to -300 pts)
    const callCenter = 1.5;
    const putCenter = -1.5;
    const distCall = 1.0 / (1.0 + Math.pow((offset - callCenter) / 5.5, 2.0));
    const distPut = 1.0 / (1.0 + Math.pow((offset - putCenter) / 5.5, 2.0));

    // Institutional strike magnet multipliers (Round 1000 > Round 500 > Round 200 > Round 100)
    let roundMult = 1.05;
    if (strike % 1000 === 0) {
      roundMult = 1.85; // 55000, 56000, 57000
    } else if (strike % 500 === 0) {
      roundMult = 1.55; // 55500, 56500, 57500
    } else if (strike % 200 === 0) {
      roundMult = 1.25; // 55200, 55400, 55600, 55800
    }

    // Deterministic pseudo-random variation per strike and expiry
    const seedC = (Math.sin(strike * 0.0137 + expHash * 0.007 + 42.12) * 43758.5453) % 1.0;
    const seedP = (Math.sin(strike * 0.0189 + expHash * 0.009 + 17.84) * 43758.5453) % 1.0;

    const isMonthly = currentExpiry.label ? currentExpiry.label.toLowerCase().includes('monthly') : false;
    const expiryMult = isMonthly ? 1.0 : 0.85;

    const baseOI = Math.round(2400000 * expiryMult);
    const baseFloor = Math.round(650000 * expiryMult);

    const rawCall = baseFloor + (baseOI * distCall * roundMult) * (0.82 + 0.36 * Math.abs(seedC));
    const rawPut = baseFloor + (baseOI * distPut * roundMult) * (0.82 + 0.36 * Math.abs(seedP));

    const callOI = Math.round(rawCall / 1000) * 1000;
    const putOI = Math.round(rawPut / 1000) * 1000;

    const callChgOI = Math.round((callOI * 0.06) * (Math.sin((strike + expHash) * 0.05) * 1.5));
    const putChgOI = Math.round((putOI * 0.06) * (Math.cos((strike + expHash) * 0.05) * 1.5));

    const callChg = ((Math.abs(seedC) * 18 - 6) * (offset < 0 ? 1.2 : 0.8)).toFixed(2);
    const putChg = ((Math.abs(seedP) * 18 - 8) * (offset > 0 ? 1.2 : 0.8)).toFixed(2);

    const cBase = Math.max(100000, callOI - callChgOI);
    const pBase = Math.max(100000, putOI - putChgOI);
    const callOIChgPct = parseFloat(((callChgOI / cBase) * 100).toFixed(2));
    const putOIChgPct = parseFloat(((putChgOI / pBase) * 100).toFixed(2));

    const record = {
      callOI,
      putOI,
      callChgOI,
      putChgOI,
      callOIChgPct,
      putOIChgPct,
      callChg: parseFloat(callChg),
      putChg: parseFloat(putChg),
      lastTickTime: Date.now()
    };

    this.persistentOICache.set(cacheKey, record);
    return record;
  }

  // Cumulative Normal Distribution
  cnd(x) {
    const a1 = 0.31938153;
    const a2 = -0.356563782;
    const a3 = 1.781477937;
    const a4 = -1.821255978;
    const a5 = 1.330274429;
    const p = 0.2316419;

    const sign = x < 0 ? -1 : 1;
    const absX = Math.abs(x);

    const t = 1.0 / (1.0 + p * absX);
    const pdf = Math.exp(-0.5 * absX * absX) / Math.sqrt(2 * Math.PI);
    const cdf = 1.0 - pdf * (a1 * t + a2 * Math.pow(t, 2) + a3 * Math.pow(t, 3) + a4 * Math.pow(t, 4) + a5 * Math.pow(t, 5));

    return sign === -1 ? 1.0 - cdf : cdf;
  }

  // Normal probability density function
  npdf(x) {
    return Math.exp(-0.5 * x * x) / Math.sqrt(2 * Math.PI);
  }

  // Calculate Black-76 Greeks and Theoretical Price (Forward-adjusted, aligned with NSE & Zerodha)
  calculateGreeks(spot, strike, daysToExpiry = 14.0, callIvPercent = null, putIvPercent = null, forwardPrice = null) {
    const T = Math.max(0.0005, daysToExpiry / 365.0);
    const r = 0.065;
    const df = Math.exp(-r * T);

    const appState = window.appState;
    const F = forwardPrice || ((appState && typeof appState.getForwardPrice === 'function')
      ? appState.getForwardPrice(spot, daysToExpiry)
      : spot * Math.exp(0.088 * T));

    const defaultBaseIv = (appState && typeof appState.getCalibratedAtmIv === 'function')
      ? appState.getCalibratedAtmIv()
      : (((appState && appState.indiaVix) || 13.5) + 1.8);

    const m = Math.log(strike / F);
    const fallbackSkew = Math.max(-1.5, Math.min(3.5, -m * 5.0));

    // Apply each leg's IV directly (no double-skewing!)
    const effCallIv = (callIvPercent !== null && callIvPercent !== undefined && callIvPercent > 0)
      ? callIvPercent
      : (defaultBaseIv + fallbackSkew);
    const effPutIv = (putIvPercent !== null && putIvPercent !== undefined && putIvPercent > 0)
      ? putIvPercent
      : (defaultBaseIv + fallbackSkew);

    const sigmaCall = Math.max(0.05, effCallIv / 100.0);
    const sigmaPut = Math.max(0.05, effPutIv / 100.0);
    const sqrtT = Math.sqrt(T);

    // Call Black-76
    const d1_c = (Math.log(F / strike) + 0.5 * sigmaCall * sigmaCall * T) / (sigmaCall * sqrtT);
    const d2_c = d1_c - sigmaCall * sqrtT;
    const Nd1_c = this.cnd(d1_c);
    const Nd2_c = this.cnd(d2_c);
    const callPrice = df * (F * Nd1_c - strike * Nd2_c);

    // Put Black-76
    const d1_p = (Math.log(F / strike) + 0.5 * sigmaPut * sigmaPut * T) / (sigmaPut * sqrtT);
    const d2_p = d1_p - sigmaPut * sqrtT;
    const Nd1_p = this.cnd(d1_p);
    const N_minus_d1_p = this.cnd(-d1_p);
    const N_minus_d2_p = this.cnd(-d2_p);
    const putPrice = df * (strike * N_minus_d2_p - F * N_minus_d1_p);

    // Greeks (Black-76)
    const callDelta = df * Nd1_c;
    const putDelta = df * (Nd1_p - 1.0);

    const npdf_c = this.npdf(d1_c);
    const npdf_p = this.npdf(d1_p);
    const callGamma = df * npdf_c / (F * sigmaCall * sqrtT);
    const putGamma = df * npdf_p / (F * sigmaPut * sqrtT);
    const callVega = (df * F * sqrtT * npdf_c) / 100.0;
    const putVega = (df * F * sqrtT * npdf_p) / 100.0;

    const callTheta = (-df * (F * npdf_c * sigmaCall) / (2 * sqrtT) - r * df * strike * Nd2_c + r * df * F * Nd1_c) / 365.0;
    const putTheta = (-df * (F * npdf_p * sigmaPut) / (2 * sqrtT) + r * df * strike * N_minus_d2_p - r * df * F * N_minus_d1_p) / 365.0;

    const callIntrinsic = Math.max(0.0, spot - strike);
    const putIntrinsic = Math.max(0.0, strike - spot);

    const roundedCall = Math.max(callIntrinsic + 0.05, Math.round(callPrice * 20) / 20);
    const roundedPut = Math.max(putIntrinsic + 0.05, Math.round(putPrice * 20) / 20);

    return {
      callPrice: roundedCall,
      putPrice: roundedPut,
      callDelta: Math.max(0, Math.min(1, callDelta)),
      putDelta: Math.max(-1, Math.min(0, putDelta)),
      gamma: callGamma,
      putGamma: putGamma,
      vega: callVega,
      putVega: putVega,
      callTheta: callTheta,
      putTheta: putTheta,
      callIV: effCallIv,
      putIV: effPutIv
    };
  }

  generateOptionChainData(spotPrice, vix) {
    const appState = window.appState;
    const liveChain = (appState && typeof appState.getLiveOptionChain === 'function')
      ? appState.getLiveOptionChain()
      : null;
    const hasLiveChain = Boolean(liveChain && liveChain.strikes && Object.keys(liveChain.strikes).length > 0);
    const effectiveSpot = (hasLiveChain && liveChain.underlyingValue > 20000) ? liveChain.underlyingValue : spotPrice;
    const atmStrike = Math.round(effectiveSpot / 100) * 100;
    const strikes = [];

    let totalCallOI = 0;
    let totalPutOI = 0;
    let maxPainStrike = atmStrike;
    let minLoss = Infinity;

    const baseIV = (hasLiveChain && liveChain.atmIV > 5)
      ? liveChain.atmIV
      : ((appState && typeof appState.getCalibratedAtmIv === 'function') ? appState.getCalibratedAtmIv() : ((parseFloat(vix) || 13.5) + 1.8));
    const dte = (appState && appState.getDaysToExpiry) ? appState.getDaysToExpiry() : 14.15;
    const fwdPrice = (hasLiveChain && liveChain.impliedForward > 20000)
      ? liveChain.impliedForward
      : ((appState && typeof appState.getForwardPrice === 'function') ? appState.getForwardPrice(effectiveSpot, dte) : effectiveSpot * Math.exp(0.088 * (dte / 365.0)));

    for (let i = -this.strikesRange; i <= this.strikesRange; i++) {
      const strike = atmStrike + i * 100;
      const liveRow = hasLiveChain ? liveChain.strikes[String(strike)] : null;

      // Single-pass skew relative to Forward (used when live leg IV is unavailable or 0)
      const m = Math.log(strike / fwdPrice);
      const modelStrikeIV = Math.max(8.0, baseIV + Math.max(-1.5, Math.min(4.0, -m * 5.0)));

      const liveCallIV = (liveRow && liveRow.call && liveRow.call.iv > 0) ? liveRow.call.iv : modelStrikeIV;
      const livePutIV = (liveRow && liveRow.put && liveRow.put.iv > 0) ? liveRow.put.iv : modelStrikeIV;

      const greeks = this.calculateGreeks(effectiveSpot, strike, dte, liveCallIV, livePutIV, fwdPrice);

      let callOI, putOI, callChgOI, putChgOI, callOIChgPct, putOIChgPct, callLtp, putLtp, callChg, putChg;
      if (liveRow) {
        callOI = liveRow.call.oi || 0;
        putOI = liveRow.put.oi || 0;
        callChgOI = liveRow.call.chgOI || 0;
        putChgOI = liveRow.put.chgOI || 0;
        callOIChgPct = liveRow.call.chgOIPct !== undefined ? liveRow.call.chgOIPct : 0;
        putOIChgPct = liveRow.put.chgOIPct !== undefined ? liveRow.put.chgOIPct : 0;
        callLtp = (liveRow.call.ltp && liveRow.call.ltp > 0) ? liveRow.call.ltp : greeks.callPrice;
        putLtp = (liveRow.put.ltp && liveRow.put.ltp > 0) ? liveRow.put.ltp : greeks.putPrice;
        callChg = liveRow.call.pChange !== undefined ? liveRow.call.pChange : (liveRow.call.change || 0);
        putChg = liveRow.put.pChange !== undefined ? liveRow.put.pChange : (liveRow.put.change || 0);
      } else {
        const oiData = this.getOrCreateStrikeOI(strike, atmStrike);
        callOI = oiData.callOI;
        putOI = oiData.putOI;
        callChgOI = oiData.callChgOI;
        putChgOI = oiData.putChgOI;
        callOIChgPct = oiData.callOIChgPct !== undefined ? oiData.callOIChgPct : 0;
        putOIChgPct = oiData.putOIChgPct !== undefined ? oiData.putOIChgPct : 0;
        callLtp = greeks.callPrice;
        putLtp = greeks.putPrice;
        callChg = oiData.callChg;
        putChg = oiData.putChg;
      }

      totalCallOI += callOI;
      totalPutOI += putOI;

      strikes.push({
        strike,
        isATM: strike === atmStrike,
        isCallITM: strike < effectiveSpot,
        isPutITM: strike > effectiveSpot,
        iv: ((liveCallIV + livePutIV) / 2).toFixed(2),
        call: {
          ltp: Number(callLtp).toFixed(2),
          chg: Number(callChg).toFixed(2),
          oi: callOI,
          chgOI: callChgOI,
          chgOIPct: callOIChgPct,
          iv: Number(liveCallIV).toFixed(2),
          delta: (greeks.callDelta >= 0 ? '+' : '') + greeks.callDelta.toFixed(3),
          gamma: (greeks.gamma * 1000).toFixed(4),
          theta: greeks.callTheta.toFixed(2),
          vega: greeks.vega.toFixed(2)
        },
        put: {
          ltp: Number(putLtp).toFixed(2),
          chg: Number(putChg).toFixed(2),
          oi: putOI,
          chgOI: putChgOI,
          chgOIPct: putOIChgPct,
          iv: Number(livePutIV).toFixed(2),
          delta: greeks.putDelta.toFixed(3),
          gamma: (greeks.putGamma * 1000).toFixed(4),
          theta: greeks.putTheta.toFixed(2),
          vega: greeks.putVega.toFixed(2)
        }
      });
    }

    // Use full NSE chain totals & Max Pain when live NSE data is present (matches Zerodha 1:1)
    if (hasLiveChain && liveChain.totalCallOI > 0) {
      totalCallOI = liveChain.totalCallOI;
      totalPutOI = liveChain.totalPutOI;
      maxPainStrike = liveChain.maxPainStrike || atmStrike;
    } else {
      strikes.forEach(target => {
        let cumulativeLoss = 0;
        strikes.forEach(s => {
          if (s.strike < target.strike) {
            cumulativeLoss += (target.strike - s.strike) * s.call.oi;
          }
          if (s.strike > target.strike) {
            cumulativeLoss += (s.strike - target.strike) * s.put.oi;
          }
        });
        if (cumulativeLoss < minLoss) {
          minLoss = cumulativeLoss;
          maxPainStrike = target.strike;
        }
      });
    }

    const pcr = (hasLiveChain && liveChain.pcr) ? Number(liveChain.pcr) : (totalPutOI / (totalCallOI || 1));

    return {
      spotPrice: effectiveSpot,
      atmStrike,
      maxPainStrike,
      totalCallOI,
      totalPutOI,
      pcr: pcr.toFixed(2),
      isLiveChain: hasLiveChain && liveChain.is_live !== false,
      chainSource: hasLiveChain ? (liveChain.source || 'NSE_LIVE') : 'BLACK76_MODEL',
      atmIV: baseIV.toFixed(2),
      strikes
    };
  }

  renderTable(containerId) {
    const container = document.getElementById(containerId);
    if (!container) return;

    const data = this.generateOptionChainData(window.appState.spotPrice, window.appState.indiaVix);
    const maxOI = Math.max(...data.strikes.map(s => Math.max(s.call.oi, s.put.oi)));

    // Update Summary Header
    const pcrEl = document.getElementById('opt-summary-pcr');
    const callOIEl = document.getElementById('opt-summary-call-oi');
    const putOIEl = document.getElementById('opt-summary-put-oi');
    const maxPainEl = document.getElementById('opt-summary-max-pain');
    const pcrNeedle = document.getElementById('pcr-needle-marker');

    const formatSentiment = (pcr) => {
      const p = parseFloat(pcr);
      if (p >= 1.25) return `${pcr} (Strong Bullish)`;
      if (p >= 1.05) return `${pcr} (Mild Bullish)`;
      if (p >= 0.90) return `${pcr} (Neutral)`;
      if (p >= 0.75) return `${pcr} (Mild Bearish)`;
      return `${pcr} (Strong Bearish)`;
    };

    if (pcrEl) {
      pcrEl.textContent = formatSentiment(data.pcr);
      const p = parseFloat(data.pcr);
      if (p >= 1.05) {
        pcrEl.style.color = 'var(--bull-green)';
      } else if (p >= 0.90) {
        pcrEl.style.color = '#F59E0B'; // Neutral gold
      } else {
        pcrEl.style.color = 'var(--bear-red)';
      }
    }

    const lotSize = (window.appState && window.appState.lotSize) || 30;

    // Helper for formatting Total Open Interest (Handles Crores, Lakhs, Lots)
    const formatTotalOI = (oi) => {
      const lakhVal = (oi / 100000).toFixed(2);
      const lotsVal = Math.round(oi / lotSize).toLocaleString('en-IN');
      const sharesVal = oi.toLocaleString('en-IN');
      if (oi >= 10000000) {
        const crVal = (oi / 10000000).toFixed(2);
        return {
          displayHtml: `${crVal} Cr <span style="font-size: 0.72rem; opacity: 0.8; font-weight: 500;">(${lakhVal} L)</span>`,
          title: `Total Open Interest: ${sharesVal} shares (${lakhVal} Lakhs / ${crVal} Cr | ${lotsVal} Lots)`
        };
      }
      return {
        displayHtml: `${lakhVal} L`,
        title: `Total Open Interest: ${sharesVal} shares (${lakhVal} Lakhs | ${lotsVal} Lots)`
      };
    };

    if (callOIEl) {
      const fmtCall = formatTotalOI(data.totalCallOI);
      callOIEl.innerHTML = fmtCall.displayHtml;
      callOIEl.title = `Call Writers Resistance: ${fmtCall.title}`;
    }
    if (putOIEl) {
      const fmtPut = formatTotalOI(data.totalPutOI);
      putOIEl.innerHTML = fmtPut.displayHtml;
      putOIEl.title = `Put Writers Support: ${fmtPut.title}`;
    }
    if (maxPainEl) {
      maxPainEl.textContent = data.maxPainStrike.toLocaleString('en-IN');
      maxPainEl.title = `Max Pain Strike: ₹${data.maxPainStrike.toLocaleString('en-IN')} (Lowest aggregate payout for option writers)`;
    }

    if (pcrNeedle) {
      // PCR range roughly 0.5 to 1.5 -> clamp 0% to 100%
      const pcrVal = parseFloat(data.pcr);
      const pct = Math.min(100, Math.max(0, ((pcrVal - 0.5) / 1.0) * 100));
      pcrNeedle.style.left = `${pct}%`;
    }

    const sourceBadge = document.getElementById('opt-chain-source-badge');
    if (sourceBadge) {
      if (data.isLiveChain) {
        sourceBadge.textContent = `🟢 LIVE NSE CHAIN (ATM IV: ${data.atmIV}%)`;
        sourceBadge.style.color = '#10B981';
        sourceBadge.style.borderColor = 'rgba(16, 185, 129, 0.4)';
      } else {
        sourceBadge.textContent = `📐 BLACK-76 MODEL (ATM IV: ${data.atmIV}%)`;
        sourceBadge.style.color = '#F59E0B';
        sourceBadge.style.borderColor = 'rgba(245, 158, 11, 0.4)';
      }
    }

    const formatOI = (oi) => {
      if (oi >= 10000000) return `${(oi / 10000000).toFixed(2)} Cr`;
      if (oi >= 100000) return `${(oi / 100000).toFixed(2)} L`;
      if (oi >= 1000) return `${(oi / 1000).toFixed(1)} k`;
      return `${oi}`;
    };

    let rowsHtml = '';
    data.strikes.forEach(s => {
      const isAtmClass = s.isATM ? 'strike-atm-row' : '';
      const callItmClass = s.isCallITM ? 'itm-call' : '';
      const putItmClass = s.isPutITM ? 'itm-put' : '';

      const callBarWidth = ((s.call.oi / maxOI) * 100).toFixed(1);
      const putBarWidth = ((s.put.oi / maxOI) * 100).toFixed(1);

      const callLots = Math.round(s.call.oi / 30).toLocaleString('en-IN');
      const putLots = Math.round(s.put.oi / 30).toLocaleString('en-IN');

      const callChgSign = s.call.chgOIPct >= 0 ? '+' : '';
      const putChgSign = s.put.chgOIPct >= 0 ? '+' : '';
      const callChgColor = s.call.chgOIPct >= 0 ? 'var(--bull-green)' : 'var(--bear-red)';
      const putChgColor = s.put.chgOIPct >= 0 ? 'var(--bull-green)' : 'var(--bear-red)';

      const callLtpChg = parseFloat(s.call.chg);
      const putLtpChg = parseFloat(s.put.chg);

      rowsHtml += `
        <tr class="${isAtmClass}">
          <!-- CALL GREEKS & DATA -->
          <td class="${callItmClass} col-call col-greek col-delta" style="font-weight: 700; color: #10B981;">${s.call.delta}</td>
          <td class="${callItmClass} col-call col-greek col-theta" style="color: #FB923C;">${s.call.theta}</td>
          <td class="${callItmClass} col-call col-greek col-vega" style="color: #94A3B8;">${s.call.vega}</td>
          <td class="${callItmClass} col-call col-iv" style="color: #C084FC;">${s.call.iv || s.iv}%</td>
          <td class="${callItmClass} oi-bar-cell col-call col-oi" title="Call OI: ${s.call.oi.toLocaleString('en-IN')} shares (${callLots} Lots) | Chg: ${(s.call.chgOI >= 0 ? '+' : '') + s.call.chgOI.toLocaleString('en-IN')}">
            <div class="oi-bar-fill-call" style="width: ${callBarWidth}%;"></div>
            <span class="oi-num">${formatOI(s.call.oi)}</span>
          </td>
          <!-- CALL OI CHG % -->
          <td class="${callItmClass} col-call col-oichg" style="text-align: center; font-family: var(--font-mono); font-size: 0.72rem; font-weight: 700; white-space: nowrap;" title="Call OI Change: ${(s.call.chgOI >= 0 ? '+' : '') + s.call.chgOI.toLocaleString('en-IN')} (${callChgSign}${s.call.chgOIPct}%)">
            <span class="tag-badge ${s.call.chgOIPct >= 0 ? 'tag-buy' : 'tag-sell'}" style="font-size: 10px; padding: 1px 5px; color: ${callChgColor}; border-color: ${callChgColor};">
              ${callChgSign}${s.call.chgOIPct.toFixed(1)}%
            </span>
          </td>
          <td class="${callItmClass} col-call col-ltp" style="color: ${callLtpChg >= 0 ? 'var(--bull-green)' : 'var(--bear-red)'}; font-weight: 700; cursor: pointer; text-decoration: underline dotted;" title="Click to view & chart ${s.strike} CE on terminal" onclick="window.app.selectAndChartStrike(${s.strike}, 'CE', ${s.call.ltp})">
            ₹${s.call.ltp} ${callLtpChg >= 0 ? '📈' : '📉'}
          </td>

          <!-- STRIKE -->
          <td class="strike-cell col-strike">
            <b>${s.strike}</b>
            ${s.isATM ? '<span class="tag-badge tag-algo" style="margin-left: 4px; font-size: 9px;">ATM</span>' : ''}
          </td>

          <!-- PUT GREEKS & DATA -->
          <td class="${putItmClass} col-put col-ltp" style="color: ${putLtpChg >= 0 ? 'var(--bull-green)' : 'var(--bear-red)'}; font-weight: 700; cursor: pointer; text-decoration: underline dotted;" title="Click to view & chart ${s.strike} PE on terminal" onclick="window.app.selectAndChartStrike(${s.strike}, 'PE', ${s.put.ltp})">
            ${putLtpChg >= 0 ? '📈' : '📉'} ₹${s.put.ltp}
          </td>
          <!-- PUT OI CHG % -->
          <td class="${putItmClass} col-put col-oichg" style="text-align: center; font-family: var(--font-mono); font-size: 0.72rem; font-weight: 700; white-space: nowrap;" title="Put OI Change: ${(s.put.chgOI >= 0 ? '+' : '') + s.put.chgOI.toLocaleString('en-IN')} (${putChgSign}${s.put.chgOIPct}%)">
            <span class="tag-badge ${s.put.chgOIPct >= 0 ? 'tag-buy' : 'tag-sell'}" style="font-size: 10px; padding: 1px 5px; color: ${putChgColor}; border-color: ${putChgColor};">
              ${putChgSign}${s.put.chgOIPct.toFixed(1)}%
            </span>
          </td>
          <td class="${putItmClass} oi-bar-cell col-put col-oi" title="Put OI: ${s.put.oi.toLocaleString('en-IN')} shares (${putLots} Lots) | Chg: ${(s.put.chgOI >= 0 ? '+' : '') + s.put.chgOI.toLocaleString('en-IN')}">
            <div class="oi-bar-fill-put" style="width: ${putBarWidth}%;"></div>
            <span class="oi-num">${formatOI(s.put.oi)}</span>
          </td>
          <td class="${putItmClass} col-put col-iv" style="color: #C084FC;">${s.put.iv || s.iv}%</td>
          <td class="${putItmClass} col-put col-greek col-vega" style="color: #94A3B8;">${s.put.vega}</td>
          <td class="${putItmClass} col-put col-greek col-theta" style="color: #FB923C;">${s.put.theta}</td>
          <td class="${putItmClass} col-put col-greek col-delta" style="font-weight: 700; color: #F43F5E;">${s.put.delta}</td>
        </tr>
      `;
    });

    container.innerHTML = rowsHtml;
    if (window.app && typeof window.app.syncOptionChainColspans === 'function') {
      window.app.syncOptionChainColspans();
    }
  }
}

window.optionChainEngine = new OptionChainEngine();
