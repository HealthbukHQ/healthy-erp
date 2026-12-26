import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# Frozen snapshot at patch time so later registry/install changes cannot alter
# what this one-time cleanup does.
BUSINESS_DOCTYPES = frozenset(
	{
		'Account', 'Account Closing Balance', 'Accounting Dimension Filter', 'Accounting Period',
		'Activity Cost', 'Address', 'Advance Payment Ledger Entry', 'Appointment',
		'Asset', 'Asset Activity', 'Asset Capitalization', 'Asset Depreciation Schedule',
		'Asset Maintenance', 'Asset Maintenance Log', 'Asset Maintenance Team', 'Asset Movement',
		'Asset Repair', 'Asset Shift Allocation', 'Asset Value Adjustment', 'BOM',
		'BOM Creator', 'BOM Update Log', 'Bank Account', 'Bank Account Balance',
		'Bank Guarantee', 'Bank Statement Import', 'Bank Statement Import Log', 'Bank Transaction',
		'Bank Transaction Rule', 'Batch', 'Bin', 'Blanket Order',
		'Budget', 'Cashier Closing', 'Comment', 'Communication',
		'Contact', 'Contract', 'Cost Center Allocation', 'Coupon Code',
		'Customer', 'Delivery Note', 'Delivery Schedule Item', 'Delivery Trip',
		'Document Follow', 'Downtime Entry', 'Dunning', 'Email Queue',
		'Employee', 'Event', 'Exchange Rate Revaluation', 'File',
		'GL Entry', 'Import Supplier Invoice', 'Installation Note', 'Invoice Discounting',
		'Issue', 'Item', 'Item Alternative', 'Item Lead Time',
		'Item Manufacturer', 'Item Price', 'Item Standard Cost', 'Item Tax Template',
		'Job Card', 'Journal Entry', 'Landed Cost Voucher', 'Lead',
		'Ledger Merge', 'Loyalty Point Entry', 'Loyalty Program', 'Maintenance Schedule',
		'Maintenance Visit', 'Master Production Schedule', 'Material Request', 'Notification Log',
		'Opportunity', 'POS Closing Entry', 'POS Invoice', 'POS Invoice Merge Log',
		'POS Opening Entry', 'POS Profile', 'Packing Slip', 'Party Link',
		'Party Specific Item', 'Payment Entry', 'Payment Ledger Entry', 'Payment Order',
		'Payment Request', 'Period Closing Voucher', 'Pick List', 'Plant Floor',
		'Price List', 'Pricing Rule', 'Process Deferred Accounting', 'Process Payment Reconciliation',
		'Process Payment Reconciliation Log', 'Process Period Closing Voucher', 'Process Statement Of Accounts', 'Process Subscription',
		'Product Bundle', 'Production Plan', 'Production Plan Schedule', 'Proforma Invoice',
		'Project', 'Project Update', 'Promotional Scheme', 'Prospect',
		'Purchase Invoice', 'Purchase Order', 'Purchase Receipt', 'Purchase Taxes and Charges Template',
		'Putaway Rule', 'Quality Feedback', 'Quality Inspection', 'Quotation',
		'Repost Accounting Ledger', 'Repost Item Valuation', 'Repost Payment Ledger', 'Request for Quotation',
		'Sales Forecast', 'Sales Invoice', 'Sales Order', 'Sales Taxes and Charges Template',
		'Serial No', 'Serial and Batch Bundle', 'Service Level Agreement', 'Share Transfer',
		'Shareholder', 'Shipment', 'Shipping Rule', 'South Africa VAT Settings',
		'Stock Closing Balance', 'Stock Closing Entry', 'Stock Entry', 'Stock Ledger Entry',
		'Stock Reconciliation', 'Stock Reservation Entry', 'Subcontracting BOM', 'Subcontracting Inward Order',
		'Subcontracting Order', 'Subcontracting Receipt', 'Subscription', 'Subscription Plan',
		'Supplier', 'Supplier Quotation', 'Supplier Scorecard', 'Tag Link',
		'Task', 'Tax Rule', 'Timesheet', 'ToDo',
		'UAE VAT Settings', 'Unreconcile Payment', 'Vehicle', 'Version',
		'Warehouse', 'Warranty Claim', 'Work Order', 'Workflow Action',
		'Workstation',
	}
)

FACILITY_SETUP_COMPANY_FIELDS = {
	"Finance Book": "finance_book_name",
	"Payment Terms Template": "template_name",
	"Cheque Print Template": "bank_name",
}


def _ensure_facility_owned_setup_fields():
	fields = {}
	for doctype, insert_after in FACILITY_SETUP_COMPANY_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		if frappe.get_meta(doctype).get_field("company"):
			continue
		fields[doctype] = [
			{
					"fieldname": "company",
					"fieldtype": "Link",
					"label": "Company",
					"options": "Company",
					"insert_after": insert_after,
					"in_standard_filter": 1,
			}
		]
	if fields:
		create_custom_fields(fields, ignore_validate=True)


def execute():
	_ensure_facility_owned_setup_fields()
	if BUSINESS_DOCTYPES:
		frappe.db.delete("Custom DocPerm", {"parent": ("in", sorted(BUSINESS_DOCTYPES))})
