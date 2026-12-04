# Get your GBM account statement

For a user who does not know where the statement is. Read it aloud to them, or point them to it.

## Source

The steps below come from GBM's help page [¿Dónde puedo consultar mis rendimientos, pérdidas y ganancias?](https://gbm.com/faqs/donde-puedo-consultar-mis-rendimientos-perdidas-y-ganancias/). The page text was checked by the repository owner against the steps below.

GBM changes its app, so tell the user to follow the labels on their screen if a step differs.

## Steps in the GBM app

The page says the month's returns, gains and losses are consolidated in each month's statement. To find it, in the GBM app:

1. Open the **Menú** (the three lines in the top corner).
2. Choose **Estados de cuenta y constancias**.
3. Choose the strategy or investment.
4. Open the **Estados de cuenta** tab and choose the year.
5. Open the PDF of the month to review.

GBM generates the statements after the first 5 business days of the month, so the previous month is not there before then.

## Which file to give the skill

| File                                 | Where                                                  | Use                                                          |
| ------------------------------------ | ------------------------------------------------------ | ------------------------------------------------------------ |
| Monthly statement PDF                | **Estados de cuenta** tab                              | Give this to `finance-import-holdings`                       |
| CFDI invoice, `.xml` or its PDF copy | Mailed with the statement, or **Constancias fiscales** | Not positions. It bills commissions and the skill refuses it |

## Other details, not confirmed against the page

These come from web-search summaries of other pages in GBM's help center, which blocks automated readers. Treat them as leads, and check them in the app.

- **The app changed name.** The old GBM+ app is replaced by a new app; the user signs in with the same email and password. See [¿Por qué ya no está disponible la app GBM+?](https://gbm.com/faqs/por-que-ya-no-esta-disponible-la-app-gbm/).
- **Trading Global:** documents download from the desktop site, under **Información general**, then **Documentos**. The summary says GBM sends two statements: one from GBM for the cash, and one from DriveWealth for fractional shares. The script reads only the GBM Casa de Bolsa statement, so enter the DriveWealth positions by hand.
- **Portafolio recomendado (GBM Advisory):** **Mis cuentas**, then **GBM Advisory**, the portfolio, and the **Rendimientos** module. It is a web page, not a statement, so enter the positions by hand. See [¿Dónde encuentro los rendimientos de mi Portafolio recomendado?](https://gbm.com/faqs/donde-encuentro-los-rendimientos-de-mi-portafolio-recomendado/).
- **Tax receipts (CFDI):** **Estados de cuenta y constancias**, then the **Constancias fiscales** tab. See [¿Cómo y dónde recibo los Comprobantes Fiscales o CFDI por mis ganancias?](https://gbm.com/faqs/como-y-donde-recibo-los-comprobantes-fiscales-o-cfdi-por-mis-ganancias/).
- For questions about the move to the new app, GBM lists `plus@gbm.com`.
