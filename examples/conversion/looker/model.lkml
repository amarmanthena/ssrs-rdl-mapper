connection: "YOUR_CONNECTION"

include: "/views/*.view.lkml"

explore: customerorders {
  from: customers
  # Add joins on shared key columns; SSRS subreport parameters show which keys link reports.
  # drillthrough to CustomerProfile passing CustomerID: use a drill link or a linked explore.
  # subreport to OrderLines passing CustomerID, Region, StartDate: use a drill link or a linked explore.
  # subreport to /Shared/ReportFooter passing ReportTitle, RunAt: use a drill link or a linked explore.
}

explore: customerprofile {
  from: profile
  # Add joins on shared key columns; SSRS subreport parameters show which keys link reports.
}

explore: lineshipments {
  from: shipments
  # Add joins on shared key columns; SSRS subreport parameters show which keys link reports.
}

explore: orderlines {
  from: orderlines
  # Add joins on shared key columns; SSRS subreport parameters show which keys link reports.
  # subreport to LineShipments passing OrderID, LineNumber: use a drill link or a linked explore.
}
