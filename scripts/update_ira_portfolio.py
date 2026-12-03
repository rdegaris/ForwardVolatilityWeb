#!/usr/bin/env python3
"""
IRA Portfolio Tracker — Prime Aggressive Model
==============================================
Runs as part of the daily signal workflow. Fetches the latest NAV/close for
each fund in the model from Yahoo Finance and writes
public/data/ira_portfolio_latest.json, which powers the private IRA widget on
the Home page (only shown to rdegaris@gmail.com).

Model assumptions:
  * The open holdings in the account statement are the 2026-12-03 baseline.
  * $600 is invested at the beginning of every month according to the Prime
    Aggressive target allocation.
  * Existing legacy holdings remain tracked but do not receive new deposits.
"""

import json
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

STARTING_BALANCE = 45_283.86
INCEPTION_DATE = "2026-12-03"
SNAPSHOT_VERSION = 3
MONTHLY_CONTRIBUTION = 600.00
MODEL_NAME = "Prime Aggressive Model"

# ticker, name, target weight (%), shares, statement price, statement balance
HOLDINGS = [
    ("ANODX", "American Century Small Cap Growth R6", 3.5, 62.205, 25.62, 1_593.70),
    ("BTMKX", "iShares MSCI EAFE Intl Idx K", 10.0, 204.850, 20.90, 4_281.37),
    ("DFEMX", "DFA Emerging Markets I", 8.5, 91.729, 41.17, 3_776.48),
    ("DFIVX", "DFA International Value I", 9.0, 121.111, 31.62, 3_829.53),
    ("FSPTX", "Fidelity Select Technology", 2.0, 17.105, 50.14, 857.65),
    ("FXAIX", "Fidelity 500 Index", 23.0, 38.886, 257.61, 10_017.43),
    ("GSIYX", "GS GQG Partners Intl Opportunities", 6.5, 132.359, 21.09, 2_791.45),
    ("PTRQX", "PGIM Total Return Bond R6", 4.0, 148.640, 11.52, 1_712.34),
    ("VEIRX", "Vanguard Equity-Income Adm", 11.0, 46.418, 103.93, 4_824.22),
    ("VGSLX", "Vanguard Real Estate Index Admiral", 3.0, 9.509, 135.20, 1_285.62),
    ("VIGAX", "Vanguard Morningstar Growth Index Admiral", 7.5, 12.881, 255.07, 3_285.55),
    ("VIMAX", "Vanguard Morningstar Mid-Cap Index Admiral", 4.5, 4.938, 404.64, 1_998.11),
    ("VMIAX", "Vanguard Materials Index Admiral", 3.0, 11.141, 114.77, 1_278.65),
    ("VSIAX", "Vanguard Morningstar Small-Cap Value Admiral", 3.5, 14.541, 104.54, 1_520.12),
    ("VUSXX", "Vanguard Treasury Money Market Investor", 1.0, 433.710, 1.00, 433.71),
    ("MKWIX", "BlackRock Global Total Return Fund", 0.0, 353.228487, 5.09, 1_797.93),
]
CASH_TICKERS = {"VUSXX"}

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "public" / "data" / "ira_portfolio_latest.json"
MAX_HISTORY = 1500


def fetch_quote(ticker: str) -> Optional[Tuple[float, Optional[float], str]]:
    """Return (last_close, previous_close, price_date) or None on failure."""
    endpoints = [
        f"https://query2.finance.yahoo.com/v8/finance/chart/{ticker}?range=10d&interval=1d",
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=10d&interval=1d",
    ]
    headers = {"User-Agent": "Mozilla/5.0"}
    for url in endpoints:
        for _ in range(2):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                result = data["chart"]["result"][0]
                timestamps = result.get("timestamp", []) or []
                closes = result["indicators"]["quote"][0].get("close", []) or []
                points = [
                    (ts, float(c)) for ts, c in zip(timestamps, closes) if ts is not None and c is not None
                ]
                if not points:
                    meta_price = result.get("meta", {}).get("regularMarketPrice")
                    if meta_price:
                        return float(meta_price), None, datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    raise ValueError("no closes")
                last_ts, last_close = points[-1]
                prev_close = points[-2][1] if len(points) > 1 else None
                price_date = datetime.fromtimestamp(last_ts, tz=ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
                return last_close, prev_close, price_date
            except Exception:
                time.sleep(0.5)
    print(f"  [IRA] WARN: failed to fetch {ticker}")
    return None


def load_previous() -> Dict:
    if OUT_FILE.exists():
        try:
            return json.loads(OUT_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    return date(value.year + month_index // 12, month_index % 12 + 1, 1)


def contribution_dates_since(last_applied: str, as_of: date) -> list[str]:
    cursor = date.fromisoformat(last_applied)
    cursor = add_months(cursor.replace(day=1), 1)
    dates = []
    while cursor <= as_of:
        dates.append(cursor.isoformat())
        cursor = add_months(cursor, 1)
    return dates


def main() -> None:
    print("=" * 60)
    print(f"IRA PORTFOLIO UPDATE — {MODEL_NAME}")
    print("=" * 60)

    previous = load_previous()
    is_current_snapshot = (
        previous.get("baseline_date") == INCEPTION_DATE
        and previous.get("snapshot_version") == SNAPSHOT_VERSION
    )
    prev_positions = (
        {p["ticker"]: p for p in previous.get("positions", [])}
        if is_current_snapshot
        else {}
    )
    today = datetime.now(ZoneInfo("America/New_York")).date()
    last_contribution_date = (
        previous.get("last_contribution_date", INCEPTION_DATE)
        if is_current_snapshot
        else INCEPTION_DATE
    )
    due_contributions = contribution_dates_since(last_contribution_date, today)
    contribution_amount = MONTHLY_CONTRIBUTION * len(due_contributions)
    model_weight = sum(weight for _, _, weight, _, _, _ in HOLDINGS)
    if round(model_weight, 4) != 100.0:
        raise ValueError(f"Prime Aggressive target weights total {model_weight}%, expected 100%")

    positions = []
    latest_price_date = None
    for ticker, name, weight, initial_shares, baseline_price, initial_balance in HOLDINGS:
        prior = prev_positions.get(ticker)
        shares = float(prior["shares"]) if prior else initial_shares
        cost_basis = (
            float(prior["cost_basis"])
            if prior
            else initial_balance
        )

        if ticker in CASH_TICKERS:
            quote = (1.00, 1.00, None)
        else:
            quote = fetch_quote(ticker)

        stale = False
        if quote is None:
            # Fall back to last known price so one bad fetch doesn't zero the widget
            price = float(prior["price"]) if prior else baseline_price
            prev_close = float(prior.get("prev_close") or price) if prior else None
            price_date = prior.get("price_date") if prior else None
            stale = True
        else:
            price, prev_close, price_date = quote

        if contribution_amount and weight > 0:
            contribution_cost = contribution_amount * weight / 100.0
            shares += contribution_cost / price
            cost_basis += contribution_cost

        if price_date and (latest_price_date is None or price_date > latest_price_date):
            latest_price_date = price_date

        value = shares * price
        day_change = shares * (price - prev_close) if prev_close else 0.0
        positions.append({
            "ticker": ticker,
            "name": name,
            "target_pct": weight,
            "shares": round(shares, 6),
            "basis_price": round(cost_basis / shares, 4) if shares else 0.0,
            "cost_basis": round(cost_basis, 2),
            "price": round(price, 4),
            "prev_close": round(prev_close, 4) if prev_close else None,
            "price_date": price_date,
            "value": round(value, 2),
            "day_change": round(day_change, 2),
            "day_change_pct": round((price / prev_close - 1) * 100, 3) if prev_close else 0.0,
            "gain": round(value - cost_basis, 2),
            "gain_pct": round((value / cost_basis - 1) * 100, 3) if cost_basis else 0.0,
            "stale": stale,
        })
        flag = " (stale)" if stale else ""
        print(f"  {ticker:6s} {shares:>10.3f} sh @ ${price:>9.2f} = ${value:>11,.2f}{flag}")

    total_value = sum(p["value"] for p in positions)
    for p in positions:
        p["current_pct"] = round(p["value"] / total_value * 100, 2) if total_value else 0.0

    total_day_change = sum(p["day_change"] for p in positions)
    prior_total = total_value - total_day_change
    total_contributed = sum(p["cost_basis"] for p in positions)
    total_gain = total_value - total_contributed

    # Daily value history (one point per price date)
    history = (
        [h for h in previous.get("history", []) if isinstance(h, dict)]
        if is_current_snapshot
        else []
    )
    hist_date = latest_price_date or datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    history = [h for h in history if h.get("date") != hist_date]
    history.append({"date": hist_date, "value": round(total_value, 2)})
    history.sort(key=lambda h: h["date"])
    history = history[-MAX_HISTORY:]

    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": MODEL_NAME,
        "inception_date": INCEPTION_DATE,
        "baseline_date": INCEPTION_DATE,
        "snapshot_version": SNAPSHOT_VERSION,
        "starting_balance": STARTING_BALANCE,
        "monthly_contribution": MONTHLY_CONTRIBUTION,
        "contributed_capital": round(total_contributed, 2),
        "last_contribution_date": due_contributions[-1] if due_contributions else last_contribution_date,
        "contribution_dates": (
            list(dict.fromkeys(previous.get("contribution_dates", []) + due_contributions))
            if is_current_snapshot
            else due_contributions
        ),
        "price_date": latest_price_date,
        "total_value": round(total_value, 2),
        "day_change": round(total_day_change, 2),
        "day_change_pct": round(total_day_change / prior_total * 100, 3) if prior_total else 0.0,
        "total_gain": round(total_gain, 2),
        "total_gain_pct": round(total_gain / total_contributed * 100, 3) if total_contributed else 0.0,
        "positions": positions,
        "history": history,
    }

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if due_contributions:
        print(
            f"  Added {len(due_contributions)} monthly contribution"
            f"{'s' if len(due_contributions) != 1 else ''}: ${contribution_amount:,.2f}"
        )
    print(f"  TOTAL: ${total_value:,.2f}  (day {total_day_change:+,.2f}, since inception {total_gain:+,.2f})")
    print(f"  Wrote {OUT_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
