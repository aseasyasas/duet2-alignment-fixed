"""Flask application instance shared by all modules.

The route modules import this instance instead of importing the entry-point
module, so ``python app.py`` and test imports cannot trigger circular imports.
"""
from flask import Flask

app = Flask(__name__, static_folder="static")
