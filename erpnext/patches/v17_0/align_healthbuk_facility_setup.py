import frappe

from erpnext.healthbuk_tenancy import copy_platform_designations


def _drop_unique_index(table: str, column: str):
	if frappe.db.db_type == "postgres":
		# Postgres has no `ALTER TABLE ... DROP INDEX`, and a failed statement
		# aborts the whole transaction (the MySQL-style except below would leave
		# every later query in this patch failing with InFailedSqlTransaction).
		indexes = frappe.db.sql(
			"""
			select indexname from pg_indexes
			where tablename = %s
				and indexdef ilike 'create unique index%%'
				and indexdef ilike %s
			""",
			(table, f"%({column})%"),
		)
		for (indexname,) in indexes:
			frappe.db.sql_ddl(f'DROP INDEX IF EXISTS "{indexname}"')
		return
	try:
		frappe.db.sql_ddl(f"ALTER TABLE `{table}` DROP INDEX `{column}`")
	except Exception:
		pass


def execute():
	for table, column in (
		("tabBranch", "branch"),
		("tabDesignation", "designation_name"),
		("tabHoliday List", "holiday_list_name"),
	):
		_drop_unique_index(table, column)

	platform = frappe.db.get_value("Company", {"is_platform_facility": 1}, "name") or frappe.db.get_value(
		"Company", {}, "name", order_by="creation asc"
	)
	if platform:
		for doctype in ("Designation", "Branch", "Holiday List"):
			frappe.db.sql(
				f"update `tab{doctype}` set company=%s where coalesce(company, '') = ''",
				(platform,),
			)

	for company in frappe.get_all(
		"Company", filters={"is_platform_facility": 0}, pluck="name", ignore_permissions=True
	):
		copy_platform_designations(company)
