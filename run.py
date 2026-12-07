"""Start the Online Student Clearance System.

    python run.py                 # development server on http://127.0.0.1:5000
    flask --app run init-db       # create tables and starter offices (--demo adds demo accounts)
    flask --app run create-admin  # create an administrator
    flask --app run backup        # timestamped backup of database + uploads
    flask --app run restore FILE  # restore a backup from instance/backups
"""
import os

from clearance import create_app

app = create_app()

if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    if debug:  # local development only: demo accounts use a public password
        from clearance.seed import seed_demo
        with app.app_context():
            seed_demo()
    app.run(debug=debug, port=int(os.environ.get("PORT", 5000)))
