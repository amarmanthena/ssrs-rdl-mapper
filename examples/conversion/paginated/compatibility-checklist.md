# Power BI paginated report migration

RDL uploads to the Power BI service as a paginated report. Work report by report:

## CustomerOrders (RDL 2016)

- [ ] Upload the .rdl to a workspace with paginated report capacity.
- [ ] Rebind each data source and set credentials; shared data sources become gateway data sources.
- [ ] Check custom code, unsupported expressions and report parts; the mapper does not read layout or code, so open the RDL and look.
- [ ] Shared dataset dsRegions: paginated reports do not use SSRS shared datasets, embed the query or point at a semantic model.
- [ ] Subreport srOrderLines -> OrderLines: upload the subreport first and fix its path.
- [ ] Subreport srFooter -> /Shared/ReportFooter: upload the subreport first and fix its path.

## CustomerProfile (RDL 2016)

- [ ] Upload the .rdl to a workspace with paginated report capacity.
- [ ] Rebind each data source and set credentials; shared data sources become gateway data sources.
- [ ] Check custom code, unsupported expressions and report parts; the mapper does not read layout or code, so open the RDL and look.

## LineShipments (RDL 2008)

- [ ] Upload the .rdl to a workspace with paginated report capacity.
- [ ] Rebind each data source and set credentials; shared data sources become gateway data sources.
- [ ] Check custom code, unsupported expressions and report parts; the mapper does not read layout or code, so open the RDL and look.

## OrderLines (RDL 2010)

- [ ] Upload the .rdl to a workspace with paginated report capacity.
- [ ] Rebind each data source and set credentials; shared data sources become gateway data sources.
- [ ] Check custom code, unsupported expressions and report parts; the mapper does not read layout or code, so open the RDL and look.
- [ ] Subreport srShipments -> LineShipments: upload the subreport first and fix its path.

## ReportFooter (RDL 2008)

- [ ] Upload the .rdl to a workspace with paginated report capacity.
- [ ] Rebind each data source and set credentials; shared data sources become gateway data sources.
- [ ] Check custom code, unsupported expressions and report parts; the mapper does not read layout or code, so open the RDL and look.
