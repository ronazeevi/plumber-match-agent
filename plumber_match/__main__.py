"""הפעלה: python -m plumber_match   ואז לפתוח http://127.0.0.1:8000"""

import uvicorn
from dotenv import load_dotenv

from .app import create_app

if __name__ == "__main__":
    load_dotenv()
    # רק מהמחשב הזה. גישה מבחוץ דורשת כניסה אמיתית, וזה חלק מהפריסה.
    uvicorn.run(create_app(), host="127.0.0.1", port=8000)
