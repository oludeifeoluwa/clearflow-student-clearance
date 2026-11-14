"""Start the Online Student Clearance System.

    python run.py                 # development server on http://127.0.0.1:5000
    flask --app run init-db       # create tables (+ demo data)
    flask --app run backup        # timestamped backup of database + uploads
    flask --app run restore FILE  # restore a backup from instance/backups
"""
import os

from clearance import create_app

app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "1") == "1", port=int(os.environ.get("PORT", 5000)))
