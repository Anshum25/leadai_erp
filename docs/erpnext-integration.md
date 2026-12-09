# ERPNext integration plan

Goal: search companies from inside ERPNext, tick the ones you want, press **Create Leads**,
and get ERPNext Leads without duplicates.

LeadAI itself (this repo) stays a separate service. A small Frappe app talks to it.

```
ERPNext desk page "LeadAI Search"
        │  (whitelisted Python methods, server side)
        ▼
LeadAI service  http://127.0.0.1:8765   (this repo, not exposed to the internet)
        │
        ▼
Overture Maps / OpenStreetMap / company websites
```

## Phase 0: look before changing anything

1. Report: OS, Python versions, how ERPNext runs (bench or Docker), Frappe/ERPNext versions,
   sites (`bench --site all list-apps` or equivalent), free RAM and disk, open ports.
2. Find out whether a staging or development site exists. Do the work there first.
3. Take a backup of the site that will get the app (`bench --site <site> backup --with-files`)
   and say where it was saved.
4. Stop and show the findings to the user before Phase 1.

## Phase 1: run the LeadAI service on the server

1. Clone `https://github.com/Anshum25/LeadAI` (private; use the GitHub access the server
   already has, or ask the user to add access, never paste tokens into files).
2. Install as in the README (venv, `pip install -r requirements.txt`, Playwright Chromium).
   It needs about 1.5 GB RAM while searching and a few GB of disk for `data/`.
3. Run it as a service (systemd, or a container if the server is Docker based), listening on
   `127.0.0.1:8765` only. Set `LEADAI_DATA` to a persistent folder.
   Hosted mode (`PORT` set) needs `LEADAI_PASSWORD`; if used, store the password in the
   Frappe app's settings, not in code.
4. Check: `curl http://127.0.0.1:8765/healthz`, then one real search through the API.

## Phase 2: Frappe app `leadai_erp`

Create with `bench new-app leadai_erp`, keep it in its own private repo
(`Anshum25/leadai_erp`), install on the staging site first.

### Settings (single doctype "LeadAI Settings")
- Service URL (default `http://127.0.0.1:8765`), password (Password field), default lead
  owner, default Lead Source.

### Custom fields on Lead (export as fixtures)
| Field | Type | Notes |
|---|---|---|
| `leadai_key` | Data, unique, read only | LeadAI company ID, e.g. `web:naroto.com` |
| `leadai_products` | Small Text | |
| `leadai_also_known_as` | Small Text | |
| `leadai_related` | Small Text | Related companies |
| `leadai_contact_role` | Data | |
| `leadai_contact_source` | Data (URL) | Page the contact name came from |
| `leadai_phone_on_website` | Check | |
| `leadai_phone_type` | Data | Mobile / Landline |
| `leadai_latitude`, `leadai_longitude` | Float | |
| `leadai_map` | Data (URL) | |
| `leadai_confidence` | Int | |
| `leadai_last_checked` | Datetime | |
| `leadai_call_result` | Select | Not called / Connected - right company / Wrong number / Not reachable / Switched off |
| `leadai_call_date` | Date | |

Verify Lead's standard field names on this ERPNext version before mapping
(expected: `lead_name`, `company_name`, `email_id`, `mobile_no`, `phone`, `website`,
`source`, `industry`, `city`, `state`, `country`).

### Mapping a LeadAI row to a Lead
- `company_name` = name; `lead_name` = contact person, else company name
- First Mobile number to `mobile_no`, first Landline to `phone`
- First email to `email_id`; website; city and state from the search
- `source` = Lead Source "LeadAI" (create if missing)
- `industry` = Industry Type of the search (create if missing)
- Address: create a linked Address from the address text if the version supports it
- All `leadai_*` fields as above

### No duplicates (most important)
Before creating, look for an existing Lead (and Customer) in this order:
1. same `leadai_key`
2. same website domain
3. same phone (compare the last 10 digits)
4. same email

If found: update empty fields only and refresh `leadai_last_checked`; never overwrite what
a salesperson typed. Report created / updated / skipped counts.

### Desk page "LeadAI Search"
- Same filters as the LeadAI page: State, City, Area, Industry or own words.
- Calls whitelisted methods that proxy to the LeadAI API (`/api/options`, `/api/areas`,
  `/api/search`, `/api/search/{id}`); the browser never talks to the service directly.
- Live results table (poll every second while websites are being checked), checkboxes,
  filters "Has email / Has phone / Has contact", a badge "Already in ERPNext" using the
  duplicate check, and a **Create Leads** button that runs as a background job for big lists.
- Roles: Sales User can search, Sales Manager and Sales User can create Leads.

### Call results
On the Lead form, a "Log call result" button that sets `leadai_call_result` and
`leadai_call_date`. Later these feed back into LeadAI's trust levels.

## Phase 3: test and hand over
- Search Ahmedabad, Plastic & Packaging, create 20 Leads, run the same create again and
  confirm 0 new duplicates.
- Check permissions with a Sales User account.
- Only after the user approves: install on the production site and `bench migrate`
  (backup first), restart as the server normally does.
- Write a short README in `leadai_erp`.

## Later (ask the user before starting)
1. Trust level per lead: Found / Likely / Verified / Confirmed.
2. Official records (GST, MCA, Udyam) where bulk use is allowed.
3. Feed call results back into LeadAI.
4. Optional owner confirmation through official WhatsApp or SMS channels.
