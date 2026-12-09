"""Industry -> Overture categories + words to look for in company names.

Categories are matched exactly. Keywords are regexes matched at the start of a
word in the company name, because many companies are filed under a vague
category such as "industrial_company".
"""
INDUSTRIES = {
    "Plastic & Packaging": (["plastic_manufacturer", "plastics_company", "rubber_and_plastics_manufacturer", "packing_supply_store"],
                            ["plast", "polym", "polyplast", "polypack", "packag", "mould", "injection"]),
    "Textile & Garments": (["textile_manufacturer", "textile_mill", "apparel_manufacturer", "clothing_company", "threads_and_yarns_wholesaler"],
                           ["textile", "fabric(s)?\\b", "garment", "yarn", "spinning", "weav", "denim", "synthetics", "apparel"]),
    "Chemicals & Dyes": (["chemical_plant"], ["chem\\b", "chemical", "dye", "pigment", "intermediates", "solvent"]),
    "Pharmaceuticals": (["pharmaceutical_company", "pharmaceutical_products_wholesaler", "biotechnology_company"],
                        ["pharma\\b", "pharmaceutical", "lifescience", "life science", "biotech", "formulation"]),
    "Engineering & Machinery": (["industrial_equipment_manufacturer", "machinery_and_tool_manufacturer", "machine_shop", "hydraulic_equipment_supplier", "automation_service", "tools_wholesaler"],
                                ["machin", "engineering works", "engineers\\b", "hydraulic", "pneumatic", "automation", "pump", "valve", "gear"]),
    "Metal, Steel & Fabrication": (["metal_fabricator", "metal_supplier", "steel_fabricator", "iron_fabricator", "metal_plating_service", "fastener_supplier", "powder_coating_service", "hardware_and_fastener_manufacturer"],
                                   ["steel", "metal", "alloy", "foundry", "casting", "forg(e|ing)", "fabricat", "ispat", "fastener"]),
    "Electrical & Electronics": (["electronic_equipment_supplier", "electronic_parts_supplier", "electrical_wholesaler", "appliance_manufacturer"],
                                 ["electrical", "electronic", "switchgear", "transformer", "cable", "control panel"]),
    "Food Processing": (["b2b_food_products", "food_beverage_distributor", "flour_mill", "bottled_water_company", "wholesale_grocer", "beverage_supplier", "dairy_farm"],
                        ["food products", "foods\\b", "agro", "spices", "masala", "namkeen", "dairy", "beverage"]),
    "Furniture": (["furniture_manufacturer", "mattress_manufacturing"], ["furniture", "furnitech", "mattress", "modular"]),
    "Automobile & Auto Parts": (["auto_company", "auto_manufacturer", "motorcycle_manufacturer", "auto_parts_store"],
                                ["auto parts", "auto component", "autotech", "automotive", "auto industries"]),
    "Printing": (["printing_service", "printing_equipment_supplier", "sign_making", "t_shirt_printing_service"], ["print", "offset", "label"]),
    "Paper": (["paper_mill"], ["paper", "corrugat", "carton", "kraft"]),
    "Jewellery & Diamonds": (["jewelry_and_watches_manufacturer"], ["jewel", "diamond", "gems\\b", "ornament"]),
    "Glass, Ceramic & Stone": (["glass_manufacturer", "granite_supplier", "glass_and_mirror_sales_service"], ["ceramic", "tiles", "granite", "marble", "glass"]),
    "Solar & Energy": (["solar_installation", "energy_company", "b2b_energy_and_utility_service"], ["solar", "renewable", "energy", "power systems"]),
    "Water Treatment": (["b2b_water_treatment_service", "water_purification_service"], ["water treatment", "aqua", "ro system", "purifi", "effluent"]),
    "Construction & Builders": (["building_or_construction_service", "building_contractor", "contractor", "home_developer", "structural_engineer"],
                                ["construction", "infra", "builder", "buildcon", "developers"]),
    "Real Estate": (["real_estate_service", "real_estate_agent", "commercial_real_estate", "property_management"], ["real estate", "realty", "properties", "estate agent"]),
    "IT & Software": (["software_development", "information_technology_company", "it_consultant", "web_designer", "it_service_and_computer_repair"],
                      ["software", "infotech", "technolab", "it solution", "web solution", "softech"]),
    "Marketing & Advertising": (["marketing_agency", "advertising_agency", "internet_marketing_service", "social_media_agency", "b2b_advertising_and_marketing_service", "b2b_marketing_consultant"],
                                ["advertis", "marketing agency", "digital marketing", "branding"]),
    "Transport & Logistics": (["freight_and_cargo_service", "freight_forwarding_agency", "motor_freight_trucking", "courier_and_delivery_service", "storage_facility", "mover"],
                              ["logistic", "transport", "roadlines", "cargo", "freight", "packers", "warehous"]),
    "Import, Export & Trading": (["exporter", "import_export_service", "b2b_international_trade_service", "wholesaler", "supplier_or_distributor"],
                                 ["exim", "export", "import", "overseas", "trading co"]),
    "Accountants & Finance": (["accountant", "tax_service", "financial_advising", "bookkeeper"], ["chartered account", "tax consult", "accountant"]),
    "Legal": (["attorney_or_law_firm", "legal_service", "notary_public"], ["advocate", "law firm", "legal", "law associates"]),
    "Hospitals & Clinics": (["hospital", "outpatient_care_facility", "doctors_office"], ["hospital", "clinic", "nursing home"]),
    "Schools & Coaching": (["school", "elementary_school", "high_school", "preschool", "tutoring_service", "college_university"], ["school", "academy", "coaching", "classes", "vidyalaya"]),
    "Hotels": (["hotel", "resort"], ["hotel", "resort"]),
    "Restaurants": (["restaurant", "indian_restaurant", "fast_food_restaurant", "vegetarian_restaurant", "cafe"], ["restaurant", "dining hall"]),
    "All Manufacturers": (["*manufacturer"], ["industries\\b", "manufactur", "mfg"]),
}
# For business-to-business industries, a name match inside these top-level groups is
# almost always wrong ("Plastic Surgery Clinic", "Steel City School").
CONSUMER = {"Hospitals & Clinics", "Schools & Coaching", "Hotels", "Restaurants"}
NOT_B2B = ["health_care", "food_and_drink", "education", "cultural_and_historic", "lodging",
           "community_and_government", "sports_and_recreation", "arts_and_entertainment",
           "geographic_entities", "lifestyle_services"]

# Listings whose names show they are something else, e.g. a "Plastic Surgery Clinic" or a
# tyre shop filed as a rubber manufacturer. Applied to business industries only.
_PEOPLE = r"surg(ery|eon)|clinic|hospital|dental|dentist|\bdr\b|doctor|physio|salon|beauty|spa\b|hair|cosmetic"
_LEISURE = r"tours?\b|travels?\b|holiday|restaurant|cafe\b|hotel|resort|school|academy|classes|coaching|tuition"
_RETAIL = r"\btyres?\b|\btires?\b|bridgestone select|yokohama club|wheel alignment|mobile shop"
BLOCK = {"*": f"({_PEOPLE}|{_LEISURE}|{_RETAIL})",
         "Automobile & Auto Parts": f"({_PEOPLE}|{_LEISURE})"}
