# Event Risk

How `finance-research-candidate` weighs government action and world events for a candidate. A price can move on a headline before it moves on a financial result, and the shorter the holding period, the more a headline matters. [`objectives.md`](./objectives.md) says which objectives apply it: `swing` and `short-term-growth` weigh it, and `long-term` notes it and does not let it decide.

This file is a method, not a list of events. It holds no current event, because an event in a guideline is stale in weeks. Every run finds the events again, from sources.

## Evidence rules

These rules come first, because this topic attracts strong opinions, the user's included.

| Kind        | What it is                                                                         | How the report treats it                                                          |
| ----------- | ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| **Fact**    | An act a primary source shows: an executive order, a Federal Register notice, a sanctions listing, a court filing, an agency release, a company filing, an official's recorded statement | Report it, with the source and date                                               |
| **Reported** | A claim from an established outlet naming its sources, not yet confirmed by a primary source | Report it as reported, name the outlet, and say what is not confirmed             |
| **Alleged** | An accusation: in a lawsuit, by a named person, or by anonymous sources             | Report it as alleged, name who alleges it, and never write it as established      |
| **Opinion** | An analyst's or commentator's view, including the user's                           | Never evidence. A report may note it as a view, labelled as one                   |

- **A claim that moves the verdict needs two independent established sources**, or one primary source. A single outlet, a social media post or an unnamed source does not move it.
- **Never write that a person or company manipulated a market, or acted with a motive, unless a regulator, a court or the outlets' own documented findings say so.** What the report can write is the effect: "an announcement was followed by a price move of X% on date Y", with the sources. Whether the timing was deliberate is not something the research can establish.
- **Conduct matters only through its effect on the asset.** Allegations about an official or an executive enter the report only when they bear on the candidate: the company's own management, a decision-maker with power over its sector, or a documented conflict of interest. Personal conduct is not a predictor of anything else. Report the allegation, its status and its source, and nothing about character.
- **The same rules apply to every government and every party.** The method does not change with who is in office.
- **Say what is not found.** A search that finds nothing is "no source found", never "nothing happened".

## 8. Policy and political risk

For the candidate, its sector and the countries it sells to or buys from, and for the actions of any large government, not only one, search the last 30 days of primary sources first (Federal Register and executive actions, Treasury sanctions lists, Commerce export controls, trade and tariff announcements, regulators' and courts' releases), then the established outlets.

Check each of these, and write the date and source of what is found:

- **Tariffs, sanctions and export controls** touching the company's products, inputs or customers, and any deadline or review date inside the holding period.
- **Regulation and antitrust:** open investigations, pending rules and court cases.
- **Government as a customer, investor or owner:** contracts, equity stakes, subsidies and their conditions.
- **Personnel:** a change in a decision-maker over the sector, or in the candidate's own leadership, as fact, reported or alleged under the evidence rules.
- **Announcement pattern:** whether the stock has moved sharply on announcements in the last 90 days, with the dates and sizes. This is the measurable form of "announcement-driven volatility".
- **Disclosed trading by officials:** periodic transaction reports that are public. Report them as disclosures. They are not evidence of intent.

## 9. Geopolitical risk

Check each of these, with sources:

- **Active conflicts and escalation:** where fighting is, where it has spread in the last 30 days, and what official or established-outlet sources say about the next step. Name the sources, and keep warnings from governments separate from events that happened.
- **Exposure of the candidate:** revenue and supply chain by country, a dependence on one region, a commodity, a shipping route or a chokepoint (a strait, a canal), and the sector's sensitivity: energy, defense, gold and metals, semiconductors, shipping, airlines.
- **Resource weight of the countries involved:** what they produce and export, and so what a disruption would move. State it as an exposure, with a source for each figure.
- **Scheduled events** inside the holding period: elections, summits, sanction reviews, central-bank meetings, ceasefire or tariff deadlines.
- **Public indicators**, from [`finance-scan-events`](../skills/finance-scan-events/SKILL.md): reporting volume and sources on a topic, and the aircraft that broadcast their position inside a region or heading toward it. They are context and never a signal on their own. Public aircraft data misses many military flights, and absence of aircraft is not evidence of calm.

## Resource and commodity-linked candidates

An oil or gas producer, a gold or metals miner, a royalty company or a commodity fund is exposed to government action as part of its business, not as noise. Its price follows a commodity that governments can restrict, tax, sanction, stockpile, buy or fight over. So sections 8 and 9 apply to these candidates for **every** objective.

**Name the actors.** The report lists the governments and bodies that can move the price of the candidate's commodity, from sources, and not from a fixed list. Look at four groups:

- the largest producers, and the alliances they belong to;
- the largest buyers and holders, including central banks;
- the governments that can sanction or restrict trade in it, among them the United States, China, Russia, the United Kingdom, Germany, France and other members of the European Union, whichever apply to this commodity;
- the governments along its transit routes, and where it is mined or drilled.

**Name the channels.** For each actor, say which of these channels is live, with a source and date, and which is not:

| Commodity            | Channels through which a government can move the price                                                                                                   |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Oil and gas          | Production quotas and alliance decisions; sanctions, embargoes and price caps on a producer's exports; releases from or purchases for strategic reserves; fighting or blockades at fields, pipelines and straits |
| Gold                 | Purchases and sales by central banks; the freezing of reserves, and sanctions that push holders toward gold; demand for a haven when tension rises; royalties and licences where it is mined |
| Industrial and critical metals (copper, lithium, nickel, rare earths, uranium) | Export bans, licences and tariffs on ore or processed metal; state ownership, royalties and licence rules where it is mined; stockpile policy; defence and industrial demand |

**Apply the evidence rules above to every link.** A channel is live only when a source shows an act or an official statement. "A government could" is not an event.

**What changes for the verdict.** The effect table below applies in full for `swing` and `short-term-growth`. For `long-term`, a live event marks the section `caution`, and the verdict and the position size change only when the issuer is sanctioned or a dated, binary event resolves inside the holding period.

**A gain from tension is still a risk.** A position that rises while tension rises falls when the tension ends. The report says which way each live event pushes the candidate, and what ends the push.

## How event risk changes the verdict

| Situation                                                                                  | Effect                                                                                  |
| ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------- |
| No live event touches the candidate                                                        | None                                                                                    |
| A live event touches the candidate and resolves **inside** the holding period (binary)     | The verdict is at most `watch`, and the plan halves the largest position                |
| A live event touches the candidate and has no date (ongoing tension)                       | Section 8 or 9 is `caution`, the plan halves the largest position and uses the lower end of the stop range |
| Sanctions, a delisting risk or a ban on the **issuer** itself                              | Red flag in `due-diligence.md`: the verdict is `avoid`                                   |
| The event helps the candidate (for example a defense or gold exposure in rising tension)   | Still `caution`: a position that rises on tension falls when the tension ends           |

For `long-term`, record the finding in the report and change nothing else, unless the issuer is sanctioned, or the candidate is resource or commodity-linked, which the section above covers.

## What to put in the report

- A dated list of the live events that matter to the candidate, each with its kind (fact, reported, alleged), its source and why it touches the candidate.
- What the research looked for and did not find.
- The event risk of each section, and the effect on the verdict from the table above.
