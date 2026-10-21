"""Turn .env.production into the YAML file `gcloud run deploy --env-vars-file` expects."""
import json
import sys

from dotenv import dotenv_values

src, dst = sys.argv[1], sys.argv[2]
values = {k: (v or "").strip() for k, v in dotenv_values(src).items()}
values["SMTP_PASSWORD"] = values.get("SMTP_PASSWORD", "").replace(" ", "")
with open(dst, "w", encoding="utf-8") as f:
    for k, v in values.items():
        if v:
            f.write(f"{k}: {json.dumps(v)}\n")
