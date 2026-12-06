from flask import Blueprint
from app.controllers.chat_controller import procesar_chat

chat_bp = Blueprint("chat_bp", __name__)

@chat_bp.route("/chat", methods=["POST"])
def chat():
    return procesar_chat()