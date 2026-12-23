import type { Schemas } from "../api/client";

const enabled=import.meta.env.MODE==="mocks"||import.meta.env.MODE==="test";
export const names = new Map<string,string>(!enabled?[]:[
  ["pri_sales19","Primary Sales"],
  ["secondary_kd_data19","Electrician Scans"],
  ["B2B_pri_sales19","Business Sales"],
]);

type Job = Schemas["WorkingStep"];
type Entry = [source:string, result:string, evidence:string, effect:string];

export const checks:Partial<Record<Job,Entry[]>>=!enabled?{}:{
  scan_tables:[
    ["pri_sales19.invoice_no","Invoice number · Text","Identifies an invoice. The same number can appear on several lines.","Keep as text to preserve leading zeros."],
    ["pri_sales19.invoice_date","Invoice date · Date","Dates identify the billing period for each sale.","Use for daily and monthly sales comparisons."],
    ["pri_sales19.retailer_code","Retailer code · Text","A store identifier appears alongside each invoice.","Keep as a candidate for grouping sales by retailer."],
  ],
  measure_tables:[
    ["pri_sales19.invoice_date","966,878 dates filled · 99.98%","152 of 967,030 rows have no invoice date.","Keep undated sales separate in time comparisons."],
    ["pri_sales19.discount_amount","Discounts · 81,423 nonzero amounts","885,607 rows have zero discount. All rows have an amount.","Use the recorded discount once per line."],
    ["pri_sales19.tax_amount","Tax · 967,030 amounts filled","All rows have numeric tax amounts. 14,006 are zero.","Keep zero tax distinct from missing tax."],
  ],
  personal_data:[
    ["retailers.mobile_no","Phone number","A mobile number can identify a person.","Hide this column from analysis."],
    ["retailers.email","Email address","Contact addresses may contain personal names.","Exclude addresses from answers."],
    ["retailers.pan_no","Tax identifier","A tax registration number may identify an individual.","Hide the entire field."],
  ],
  data_problems:[
    ["sales_orders.product_id","18 missing product codes","18 of 2,400 orders cannot be assigned to a product.","Keep these orders in totals and group them as unassigned."],
    ["sales_orders.qty","7 missing quantities","Unit counts are blank on 7 orders.","Flag these orders for review before calculating unit prices."],
    ["sales_orders.net_amount","4 negative order amounts","The net amount is below zero on 4 orders.","Confirm whether these are refunds before adjusting revenue."],
  ],
  describe:[
    ["pri_sales19.invoice_no","Invoice Number","The invoice identifier labels a bill, not an individual item.","Propose a business label for invoice counts."],
    ["pri_sales19.invoice_date","Invoice Date","The billing date determines when the invoice was issued.","Distinguish billing from dispatch dates."],
    ["pri_sales19.retailer_code","Retailer Code","This field identifies the retailer associated with a sale.","Use this label when grouping by store."],
  ]
};

export const reports:Partial<Record<Job,Entry[]>>=!enabled?{}:{
  personal_data:[
    ...checks.personal_data??[],
    ["retailers.retailer_name","Retailer name","A store may trade under its owner’s name.","Use retailer codes instead."],
    ["electricians.full_name","Full name","Directly identifies an electrician.","Hide names and count unique IDs."],
    ["electricians.phone","Phone number","A personal contact number is present.","Hide the phone field."],
    ["electricians.aadhaar_no","Identity number","Government identifiers are sensitive.","Exclude the column entirely."],
    ["employees.employee_name","Employee name","A name identifies a staff member.","Group by department instead."],
    ["employees.personal_email","Private email","The field contains personal contact information.","Hide addresses."],
    ["employees.phone","Phone number","This is an employee contact field.","Hide phone numbers."],
    ["employees.bank_account_no","Bank account","Financial account identifiers are sensitive.","Exclude account details."],
    ["secondary_kd_data19.remarks","Free text","Notes may contain personal details.","Mask personal information before analysis."],
  ],
  data_problems:[
    ...checks.data_problems??[],
    ["pri_sales19.invoice_date","152 undated sales","A missing date prevents assignment to a billing period.","Keep an undated group."],
    ["pri_sales19.retailer_code","96 missing retailer codes","These lines cannot be attributed to a retailer.","Retain them in overall sales."],
    ["pri_sales19.tax_amount","14,006 zero tax amounts","Zero may mean exempt sales or missing tax calculations.","Check exemptions before reporting tax."],
    ["pri_sales19.invoice_no","12 blank invoice numbers","Distinct invoice counts could be understated.","Review the missing references."],
    ["retailers.city","8 missing cities","Regional reports would omit these stores.","Group as unknown."],
    ["retailers.state","3 inconsistent state labels","Variations would split the same state into separate groups.","Confirm a common spelling."],
    ["retailers.dist_id","2 missing distributors","Two stores have no assigned distributor.","Keep both under unassigned."],
    ["retailers.onboarded_on","4 missing start dates","Tenure cannot be calculated for these stores.","Omit them from tenure averages."],
    ["products.sku","2 repeated codes","A code refers to multiple products.","Use product IDs for matching."],
    ["products.list_price","1 zero price","A free item and an unset price look alike.","Confirm the intended price."],
    ["products.category_code","3 missing categories","Three items cannot be grouped by category.","Use an uncategorised group."],
    ["products.uom","2 unit labels missing","Quantities may mix boxes and individual units.","Confirm units before summing."],
    ["electricians.joined_on","9 missing join dates","The registration month is unknown.","Exclude from monthly sign-up counts."],
    ["electricians.tier","6 unassigned tiers","Rewards cannot be grouped by tier.","Report an unassigned tier."],
    ["employees.manager_id","5 unmatched managers","These references have no matching employee.","Check reporting lines."],
    ["employees.department","2 empty departments","Headcount by department would be incomplete.","Include an unassigned group."],
    ["secondary_kd_data19.scan_id","32 repeated scan IDs","Duplicate scans may inflate points.","Check for retries before counting scans."],
    ["secondary_kd_data19.points","14 negative rewards","Adjustments may reverse earlier points.","Verify reversals before summing rewards."],
    ["secondary_kd_data19.invoicedate","63 missing dates","These scans cannot be placed in a billing period.","Keep them in a separate date group."],
    ["secondary_kd_data19.coils","11 zero coil counts","Scans have no associated units.","Verify whether these are test scans."],
  ],
  describe:[
    ["pri_sales19","Primary Sales","Invoice numbers, dates and retailer codes indicate billed sales.","Clarifies the abbreviation and numeric suffix."],
    ["secondary_kd_data19","Electrician Scans","Scan codes, electrician references and points indicate reward activity.","Avoid counting scans as sales."],
    ["B2B_pri_sales19","Business Sales","The source describes business-to-business sales.","Distinguish these transactions from retail sales."],
    ["sec_kd_scan_tbl","Coil Scans","Scan codes, coil counts and electrician references identify scans.","Keep separate from invoices."],
    ["beat_plans","Retailer Visit Plans","The catalog describes scheduled retailer visits.","Separate planned visits from completed ones."],
    ["zone_master","Sales Zones","The table lists sales territories used by other tables.","Clarify which zones the records represent."],
    ["territory_mapping","Sales Rep Coverage","The catalog links sales reps to their territories.","Identify the owner of each sales area."],
    ["discount_slabs","Order Discount Bands","Discount rules vary by order size.","Clarify how order quantities affect discounts."],
  ],
};
