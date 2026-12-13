"""2025 reference-guide scenarios, not legal determinations. Applicability must be established externally."""
import math

def estimate(regulation, *, score, revenue, exposed=0, days=194, assets=None, violations=(), rate=None, count=2, consent_order=False, cooperation=False, settlement_factor=.15):
    if not 0<=score<=1 or revenue<=0 or min(exposed,days,count)<0: raise ValueError('Invalid inputs')
    if any(v<0 for v in violations) or (rate is not None and rate<0): raise ValueError('Negative inputs')
    if regulation=='FTC':
        return min(exposed*53088*days,revenue) if consent_order else 0
    if regulation=='SEC': return count*(591127 if rate is None else rate)
    if regulation=='HIPAA':
        if rate is None: raise ValueError('Specify per-violation rate within applicable tier')
        return sum(min(v*rate,2190294) for v in violations)
    if regulation=='OCC':
        if assets is None or assets<=0: raise ValueError('Positive assets required')
        daily=12567 if score>=.7 else 62829 if score>=.4 else 2513215
        return min(daily*min(days,30),.01*assets)
    if regulation=='CCPA_reg': return exposed*(7988 if score<.4 else 2663)
    if regulation=='CCPA_civil': return exposed*(107+692*(1-score))
    if regulation=='BIPA':
        if not 0<=settlement_factor<=1: raise ValueError('Invalid settlement factor')
        return exposed*(5000 if score<.4 else 1000)*settlement_factor
    if regulation=='NYDFS':
        if assets is None or assets<=0: raise ValueError('Positive assets required')
        # Explicit normalization to stated reference assets; guide printed formula omits this.
        return min(500000*(assets/50000000)**.31*(1-score)**1.8*(.6 if cooperation else 1),100000000)
    raise ValueError('Unsupported regulation')
