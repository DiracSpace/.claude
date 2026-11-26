# Get your GBM account statement

For a user who does not know where the statement is. Read it aloud to them, or point them to it.

Source: GBM's help page [¿Dónde puedo consultar mis rendimientos, pérdidas y ganancias?](https://gbm.com/faqs/donde-puedo-consultar-mis-rendimientos-perdidas-y-ganancias/). The page blocks automated readers, so these steps come from a web-search summary of it. GBM changes its app, so tell the user to follow the labels on their screen if a step differs.

## Steps in the GBM app

The old GBM+ app is replaced by the **GBM App**. The user signs in with the same email and password.

1. Open the menu (the three lines in the top corner).
2. Choose **Estados de cuenta y constancias**.
3. Choose the strategy or investment.
4. Open the **Estados de cuenta** tab and choose the year.
5. Open the PDF of the month to review.

The statement shows the month's returns, gains and losses. GBM generates it after the first 5 business days of the month, so the previous month is not there before then.

## Which file to give the skill

| File                                  | Where                                      | Use                                                            |
| ------------------------------------- | ------------------------------------------ | -------------------------------------------------------------- |
| Monthly statement PDF                 | **Estados de cuenta** tab                  | Give this to `finance-import-holdings`                         |
| CFDI invoice, `.xml` or its PDF copy  | Mailed with the statement, or **Constancias fiscales** | Not positions. It bills commissions and the skill refuses it |

## Other products

- **Trading Global:** download from the desktop site, under **Información general**, then **Documentos**. GBM sends two statements: one from GBM for the cash, and one from DriveWealth for fractional shares. The script reads only the GBM Casa de Bolsa statement, so enter the DriveWealth positions by hand.
- **Portafolio recomendado (GBM Advisory):** open **Mis cuentas**, choose **GBM Advisory**, pick the portfolio and scroll to **Rendimientos**. It is a web page, not a statement, so enter the positions by hand.

When the user cannot find an option, GBM lists `plus@gbm.com` for questions about the move to the new app.
