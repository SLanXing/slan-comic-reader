"""应用入口（PLAP manifest target: app.main:app）。"""
from app.api.app import create_app

app = create_app()
