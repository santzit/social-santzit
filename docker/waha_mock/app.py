import uuid

from flask import Flask, jsonify, request

app = Flask(__name__)


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/sendText", methods=["POST"])
def send_text():
    data = request.get_json(force=True)
    # Return a fake message id
    return jsonify({"messages": [{"id": f"mock-{uuid.uuid4()}"}]})


@app.route("/sendMedia", methods=["POST"])
def send_media():
    data = request.get_json(force=True)
    return jsonify({"messages": [{"id": f"mock-{uuid.uuid4()}"}]})


@app.route("/sessions/<session>", methods=["GET"])
def session_status(session):
    # Example status
    return jsonify({"session": session, "status": "CONNECTED"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3000)
