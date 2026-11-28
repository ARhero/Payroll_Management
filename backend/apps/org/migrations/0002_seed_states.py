from django.db import migrations

# (code, name, is_union_territory). Codes follow the common two-letter vehicle/GST-style codes.
STATES = [
    ("AN", "Andaman and Nicobar Islands", True),
    ("AP", "Andhra Pradesh", False),
    ("AR", "Arunachal Pradesh", False),
    ("AS", "Assam", False),
    ("BR", "Bihar", False),
    ("CH", "Chandigarh", True),
    ("CG", "Chhattisgarh", False),
    ("DH", "Dadra and Nagar Haveli and Daman and Diu", True),
    ("DL", "Delhi", True),
    ("GA", "Goa", False),
    ("GJ", "Gujarat", False),
    ("HR", "Haryana", False),
    ("HP", "Himachal Pradesh", False),
    ("JK", "Jammu and Kashmir", True),
    ("JH", "Jharkhand", False),
    ("KA", "Karnataka", False),
    ("KL", "Kerala", False),
    ("LA", "Ladakh", True),
    ("LD", "Lakshadweep", True),
    ("MP", "Madhya Pradesh", False),
    ("MH", "Maharashtra", False),
    ("MN", "Manipur", False),
    ("ML", "Meghalaya", False),
    ("MZ", "Mizoram", False),
    ("NL", "Nagaland", False),
    ("OD", "Odisha", False),
    ("PY", "Puducherry", True),
    ("PB", "Punjab", False),
    ("RJ", "Rajasthan", False),
    ("SK", "Sikkim", False),
    ("TN", "Tamil Nadu", False),
    ("TS", "Telangana", False),
    ("TR", "Tripura", False),
    ("UP", "Uttar Pradesh", False),
    ("UK", "Uttarakhand", False),
    ("WB", "West Bengal", False),
]


def seed(apps, schema_editor):
    State = apps.get_model("org", "State")
    for code, name, is_ut in STATES:
        State.objects.update_or_create(
            code=code, defaults={"name": name, "is_union_territory": is_ut}
        )


class Migration(migrations.Migration):
    dependencies = [("org", "0001_initial")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
