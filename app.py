"""Flask application factory for OmniPlan."""

from flask import (
    Flask, jsonify, make_response, redirect, render_template, request, session, url_for,
)
from werkzeug.exceptions import HTTPException

import db
from blueprints.attachments import attachments
from blueprints.auth import auth, current_member, member_payload
from blueprints.calendar import calendar
from blueprints.courses import courses
from blueprints.members import members
from blueprints.scheduling import scheduling
from blueprints.segment_types import segment_types
from blueprints.segments import segments
from blueprints.stats import stats
from blueprints.tasks import tasks
from blueprints.workflows import workflows
from config import app_config


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(app_config())
    if test_config is not None:
        app.config.update(test_config)

    db.init_app(app)
    with app.app_context():
        db.init_db()

    app.register_blueprint(auth)
    app.register_blueprint(attachments)
    app.register_blueprint(calendar)
    app.register_blueprint(courses)
    app.register_blueprint(members)
    app.register_blueprint(scheduling)
    app.register_blueprint(segment_types)
    app.register_blueprint(segments)
    app.register_blueprint(tasks)
    app.register_blueprint(stats)
    app.register_blueprint(workflows)

    @app.get("/")
    def index():
        member = current_member()
        if member is None:
            return redirect(url_for("login_page"))
        shell = render_template(
            "shell.html",
            project_name=app.config["PROJECT_NAME"],
            user=member_payload(member),
            csrf_token=session["csrf_token"],
        )
        response = make_response(shell)
        response.cache_control.no_store = True
        return response

    @app.get("/login")
    def login_page():
        if current_member() is not None:
            return redirect(url_for("index", _anchor="/courses"))
        return render_template("login.html", project_name=app.config["PROJECT_NAME"])

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        if not request.path.startswith("/api/"):
            return error

        messages = {400: "请求参数无效", 404: "接口不存在", 405: "请求方法不支持"}
        message = messages.get(error.code, "请求失败")
        if error.description != type(error).description:
            message = error.description
        response = error.get_response()
        response.set_data(app.json.dumps({"error": message}))
        response.mimetype = "application/json"
        return response

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host=app.config["HOST"], port=app.config["PORT"])
