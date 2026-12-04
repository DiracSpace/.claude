# Due Diligence

The checklist `finance-research-candidate` applies to one candidate. Nothing is truly safe: every investment risks loss. The goal is to remove avoidable risk through basic due diligence, so that a position is reasonable for the user's goal, horizon and risk tolerance. [`objectives.md`](./objectives.md) says which checks weigh most for each objective.

## Method

- Use the last 3 to 5 years and the most recent quarters. Prefer consistent or improving results over one-off spikes.
- Read the candidate's registered sources first: the issuer's own documents that [`finance-register-source`](../skills/finance-register-source/SKILL.md) keeps in `{store}/sources/`. Cite each figure as the document, its page and its as-of date, and mark a figure from an old document as the guideline in [`store.md`](./store.md) says. The registered site is where to look for anything newer.
- Use primary sources first, then cross-check with a data provider:

  | Asset    | Primary source                                                  |
  | -------- | --------------------------------------------------------------- |
  | US stock | SEC EDGAR: 10-K, 10-Q, 8-K, proxy statement                     |
  | Fibra    | BMV and CNBV reports, the issuer's investor presentations       |
  | ETF      | prospectus, factsheet and holdings file from the fund's sponsor |

- Write the source URL and the as-of date next to every figure. Mark a figure **unverified** when only a data provider shows it. Write **not found** when no source shows it. Never estimate a figure and present it as found.
- Ignore hype, hot tips and price targets without a stated method.
- Skip a candidate the research cannot explain after reasonable effort.

## 1. What it is

| Asset | Answer                                                                                                 |
| ----- | ------------------------------------------------------------------------------------------------------ |
| Stock | How the company makes money; core products, customers, competitive advantage (moat)                    |
| Fibra | Property types (industrial, retail, offices, hotels, mixed), geographic concentration, tenant quality  |
| ETF   | The index or strategy it tracks, how it is weighted, whether it is passive or active                   |

## 2. Financial health and sustainability

| Asset | Check                                                                                                                                                             |
| ----- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Stock | Revenue and earnings trend, profit margins, free cash flow, debt (Debt/Equity or Debt/EBITDA), liquidity                                                         |
| Fibra | Occupancy, Net Operating Income (NOI), Funds From Operations (FFO) and Adjusted FFO (AFFO), distribution coverage (payout against AFFO), Loan-to-Value, lease terms |
| ETF   | Expense ratio (lower is better), tracking error against the index, Assets Under Management (larger is more liquid), concentration of the top 10 holdings          |

## 3. Valuation

Compare to the candidate's own history and to peers. A great business at a terrible price is a bad investment; look for a margin of safety.

| Asset | Measures                                                                            |
| ----- | ----------------------------------------------------------------------------------- |
| Stock | P/E, EV/EBITDA, Price/Book, free-cash-flow yield                                    |
| Fibra | P/FFO, distribution yield, premium or discount to NAV                               |
| ETF   | Cost and performance against comparable funds                                       |

## 4. Management, governance and transparency

Capital allocation record, honesty in communication, insider buying and selling, scandals or restatements. For a Fibra or ETF: the sponsor's reputation and alignment of interests.

## 5. Industry, macro and specific risks

- Competitive position and industry health.
- Macro sensitivity: interest rates matter most for Fibras; also economic cycles, regulation, and nearshoring for industrial Fibras in Mexico.
- Read the risk-factors section of the official filing. Look for concentration (customers, properties, sectors), litigation and regulatory issues.

## 6. Liquidity and tradability

Average daily volume and bid-ask spread. An illiquid name, such as some small Fibras or stocks, is hard and costly to exit.

## 7. Fit

Whether the candidate matches the user's time horizon, risk tolerance and portfolio. Size it small and prefer broad diversification over concentrated bets. [`objectives.md`](./objectives.md) holds the size caps.

## 8 and 9. Policy and geopolitical risk

Government action and world events. [`event-risk.md`](./event-risk.md) holds the method, the evidence rules and the effect on the verdict. Sections 8 and 9 are required for `swing` and `short-term-growth`, and for every resource or commodity-linked candidate whatever the objective. For any other `long-term` candidate, record what the research finds and change nothing else, unless the issuer is sanctioned.

## Red flags

Any one of these makes the verdict `avoid`:

- A Fibra or stock whose distribution exceeds AFFO or free cash flow, or whose high yield rests on no sustainable cash flow.
- A going-concern warning, a restatement, or an unresolved governance scandal.
- Average daily volume or spread that the objective cannot tolerate.
- A business or fund the research cannot explain.
- Sanctions, a ban or a delisting risk on the issuer itself.

## Verdict

| Verdict | Meaning                                                                                  |
| ------- | ---------------------------------------------------------------------------------------- |
| `pass`  | Sections 1 to 9 that apply are sound, no red flag, valuation reasonable for the objective |
| `watch` | A sound business or fund at a poor price, a key figure **not found**, or a live dated event, as `event-risk.md` says; revisit later |
| `avoid` | A red flag, or a fit that the objective rules out                                        |

## Model inputs

Every report ends with the three figures `finance-project-growth` needs. State the basis of each:

- **Price** and its as-of date.
- **Annualized volatility**, from at least one year of price history.
- **Annual return assumption.** Use a conservative long-run figure with a stated basis, such as the long-run return of the asset's index. Never use a price target or a past one-year gain.
