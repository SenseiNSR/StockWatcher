# Bot #4 (ML bot): first results, 16 Dec 2026

## What it is
A gradient-boosted tree model (scikit-learn) scores each Nifty 50 stock every evening from 17 price and
volume features. It is asked one question: will this stock beat the typical Nifty 50 stock over the next 10
trading days, starting from tomorrow's open? The bot holds the top 5, sells a stock once it drops below #10
(after at least 14 days) or hits an 8% stop-loss, and pays full Indian charges and slippage.

## How it was tested
- Train on 2013–2022, choose settings on 2023 (validation), test on 1 Jan 2024 – 16 Dec 2026.
- Features use only data up to each day's close. Labels start at the next open. Training rows must have
  their label fully known before the cut-off.

## Results

| | Unseen years (from 1 Jan 2024) | Nifty 50 |
|---|---|---|
| Return | +40.1% | +18.1% |
| Worst drop | 22.5% | |
| Closed trades | 255 | |
| Win rate | 56.5% | |
| Profit factor | 1.29 | |
| Charges | ₹1,36,690 | |

Model quality on the test years: AUC 0.498 (0.5 is a coin toss) and direction right 50.1% of the time. Its
top 5 picks moved +0.67% per 10 days against +0.48% for the average stock, beating it on 52% of days.

## Why the headline number isn't trustworthy
1. **The test years were looked at twice.** The first design (selling only on a low score) never sold,
   lost on all 14 closed trades and had a 40.6% worst drop, though it still showed +26.9% from stocks it kept.
   I fixed the design after seeing that, so the test is no longer fully clean.
2. **The result depends on the start date.** The same bot, retrained before each start:

| Start | ML bot | Nifty 50 | Worst drop | Trades | Win rate | Profit factor |
|---|---|---|---|---|---|---|
| 1 Jan 2024 | +33.7% | +18.1% | 25.9% | 253 | 55.3% | 1.26 |
| 1 Feb 2024 | +6.8% | +18.3% | 20.7% | 247 | 51.0% | 1.08 |
| 1 Mar 2024 | −14.8% | +14.9% | 26.8% | 249 | 48.6% | 0.89 |
| 1 Apr 2024 | +2.8% | +14.3% | 26.8% | 234 | 47.4% | 1.03 |
| 1 May 2024 | −3.6% | +13.3% | 20.3% | 246 | 51.2% | 0.97 |
| 1 Jun 2024 | +26.1% | +10.3% | 16.7% | 203 | 53.2% | 1.29 |

It beat the Nifty in 2 of 6 runs, averaging +8.5% against the Nifty's +14.9%. The standard 3-year
backtest from 18 Dec 2023 gave +16.2% against +19.8%. Even rerunning from 1 Jan 2024 gave +33.7% instead of
+40.1%, because of small differences in Yahoo's data between downloads.

## Conclusion
Price and volume alone give, at best, a very small edge that doesn't reliably survive charges. That matches
the research: daily stock direction is close to random, and most published models overfit. The bot runs
live on paper from 17 Dec 2026, which is the only fully clean test. News sentiment can be tried once
`data/news.db` has a few months of headlines.
