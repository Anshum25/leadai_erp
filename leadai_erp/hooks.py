app_name = "leadai_erp"
app_title = "LeadAI"
app_publisher = "Anshum25"
app_description = "Find businesses in any Indian city by industry and turn them into ERPNext Leads"
app_email = "anshum25@users.noreply.github.com"
app_license = "mit"

required_apps = ["erpnext"]

# Buttons on the Lead form ("Log call result") and Lead list ("LeadAI Search").
doctype_js = {"Lead": "public/js/lead.js"}
doctype_list_js = {"Lead": "public/js/lead_list.js"}

# Lead custom fields, Lead Source "LeadAI" and default settings. Safe to run again.
after_install = "leadai_erp.install.after_install"
after_migrate = "leadai_erp.install.after_install"
before_uninstall = "leadai_erp.install.before_uninstall"

doc_events = {"Lead": {"on_update": "leadai_erp.leadai.calls.on_lead_update"}}
