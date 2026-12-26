"""蓝图注册"""

from __future__ import annotations

from flask import Flask


def register_blueprints(app: Flask) -> None:
    from . import diagnostics, health, journals, records, reports

    app.register_blueprint(health.bp)
    app.register_blueprint(records.bp)
    app.register_blueprint(reports.bp)
    app.register_blueprint(diagnostics.bp)
    app.register_blueprint(journals.bp)

    from ..web.partners import bp as partners_bp
    from ..web.accounts import bp as accounts_bp
    from ..web.client_setup import bp as client_setup_bp
    from ..web.periods import bp as periods_bp
    from ..web.templates_analysis import bp as templates_bp
    from ..web.views import bp as web_bp

    app.register_blueprint(web_bp)
    app.register_blueprint(accounts_bp)
    app.register_blueprint(client_setup_bp)
    app.register_blueprint(partners_bp)
    app.register_blueprint(templates_bp)
    app.register_blueprint(periods_bp)
