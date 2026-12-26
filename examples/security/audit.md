# SSRS security audit

critical: 2 | high: 0 | medium: 0 | low: 3 | info: 1

- **critical** `embedded-password` in **OrderLines**: Data source OrdersDb has a password in its connection string. Move it to a shared data source with stored credentials on the server, then rotate the password.
  - Evidence (redacted): `Data Source=sql-orders.example.local;Initial Catalog=Orders;User ID=***;Password=***`
- **critical** `embedded-password` in **OrderLines.rdl**: A password appears in the report definition. Rotate it and move credentials to the server.
  - Evidence (redacted): `Password=***`
- **low** `hidden-parameter-no-default` in **OrderLines**: Hidden parameter CustomerID has no default; callers can set it through the URL or API, so do not treat it as a security filter.
- **low** `hidden-parameter-no-default` in **OrderLines**: Hidden parameter Region has no default; callers can set it through the URL or API, so do not treat it as a security filter.
- **low** `hidden-parameter-no-default` in **OrderLines**: Hidden parameter StartDate has no default; callers can set it through the URL or API, so do not treat it as a security filter.
- **info** `custom-code` in **CustomerOrders**: Custom VB code present (8 lines: FormatTitle, RiskBand).
