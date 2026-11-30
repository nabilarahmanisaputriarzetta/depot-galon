import shutil
import os
from datetime import datetime

DB_PATH = "/opt/data/depot-app/depot.db"
BACKUP_DIR = "/opt/data/depot-app/backups"

def backup_database():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(BACKUP_DIR, f"depot_backup_{timestamp}.db")
    if os.path.exists(DB_PATH):
        shutil.copy2(DB_PATH, backup_path)
        print(f"Database successfully backed up to {backup_path}")
        return backup_path
    else:
        print("Database not found!")
        return None

if __name__ == "__main__":
    backup_database()
