"""Pages for logged-in customers."""
from flask import Blueprint, render_template, session

from helpers import login_required

bp = Blueprint("bank", __name__)


@bp.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html", name=session["full_name"])
