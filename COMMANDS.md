# Outreach Engine: commands

Run these in PowerShell.

## Start the dashboard

```powershell
cd "C:\Users\harsh\Downloads\Claude\Outreach Engine"
.venv\Scripts\python run.py
```

The dashboard opens at http://127.0.0.1:5050. Press **Ctrl+C** in the PowerShell window to stop it.

## Use it on your phone (same Wi-Fi)

Set a password first in the dashboard (**Settings > Password**), then stop the dashboard and start it with:

```powershell
.venv\Scripts\python run.py --phone
```

Open the address it prints (like `http://192.168.1.5:5050`) on your phone.
