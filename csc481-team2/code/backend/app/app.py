from email.mime import message
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import re
import wave
from math import log2
from wsgiref import headers
from wsgiref import headers
from flask import Flask, jsonify, render_template, request, send_file
from PIL import Image, UnidentifiedImageError
from services.image_lsb import embed as embed_image
from services.crypto import encrypt, decrypt
from services.detection import analyze_image_lsb
from services.image_lsb import (
    embed as embed_image_matching,
    extract as extract_image_matching,
)

from services.audio_lsb import (
    embed as embed_audio,
    extract as extract_audio,
    decrypt as decrypt_audio_message,
)
from services.zero_width_text import (
    embed as embed_zero_width,
    extract as extract_zero_width,
)
from services.detection import (
    analyze_image_lsb,
    analyze_audio_lsb,
    analyze_zero_width_text,
)
from services.report_generator import create_experiment_report

BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__, template_folder="templates")
# Reject files larger than 500 MB.
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024

# Create a private folder beside app.py for uploaded images.
IMAGE_UPLOAD_FOLDER = Path(app.root_path) / "private_uploads"
IMAGE_UPLOAD_FOLDER.mkdir(exist_ok=True)
AUDIO_UPLOAD_FOLDER = Path(app.root_path) / "private_audio_uploads"
AUDIO_UPLOAD_FOLDER.mkdir(exist_ok=True)
ZERO_WIDTH_UPLOAD_FOLDER = Path(app.root_path) / "private_zero_width_uploads"
ZERO_WIDTH_UPLOAD_FOLDER.mkdir(exist_ok=True)
REPORT_FOLDER = BASE_DIR / "private_reports"
REPORT_FOLDER.mkdir(parents=True, exist_ok=True)
IMAGE_OUTPUT_FOLDER = Path(app.root_path) / "private_outputs"
IMAGE_OUTPUT_FOLDER.mkdir(exist_ok=True)
AUDIO_OUTPUT_FOLDER = Path(app.root_path) / "private_audio_outputs"
AUDIO_OUTPUT_FOLDER.mkdir(exist_ok=True)    
ZERO_WIDTH_OUTPUT_FOLDER = Path(app.root_path) / "private_zero_width_outputs"
ZERO_WIDTH_OUTPUT_FOLDER.mkdir(exist_ok=True)

MAX_DIMENSION = 4000


@app.route("/")
def home():
    return render_template("image_stego.html")
@app.get("/audio")
def audio_stego():
    return render_template("audio_stego.html")

@app.get("/zero-width")
def zero_width_stego():
    return render_template("zero_width_stego.html")


@app.post("/api/v1/uploads")
def upload_png():
    uploaded_file = request.files.get("image")

    if not uploaded_file or uploaded_file.filename == "":
        return jsonify({"error": "Please select a PNG image."}), 400

    image_data = uploaded_file.read()

    try:
        # Verify that the file contents are a real image.
        with Image.open(BytesIO(image_data)) as image:
            image.verify()

        # Reopen the image and confirm it is PNG and not too large.
        with Image.open(BytesIO(image_data)) as image:
            if image.format != "PNG":
                return jsonify({"error": "Only genuine PNG images are allowed."}), 415

            if image.width > MAX_DIMENSION or image.height > MAX_DIMENSION:
                return jsonify({"error": "Image dimensions are too large."}), 413

    except (UnidentifiedImageError, OSError):
        return jsonify({"error": "The file is not a valid PNG image."}), 415

    # Create a safe server-side filename.
    upload_id = uuid4().hex
    saved_path = IMAGE_UPLOAD_FOLDER / f"{upload_id}.png"
    saved_path.write_bytes(image_data)

    return jsonify({
        "message": "Image uploaded successfully.",
        "upload_id": upload_id
    }), 201
@app.post("/api/v1/analyze")
def analyze_png():
    data = request.get_json(silent=True) or {}
    upload_id = data.get("upload_id", "")

    if not re.fullmatch(r"[a-f0-9]{32}", upload_id):
        return jsonify({"error": "Invalid upload ID."}), 400

    input_path = IMAGE_UPLOAD_FOLDER / f"{upload_id}.png"

    if not input_path.exists():
        return jsonify({"error": "Uploaded image was not found."}), 404

    analysis_path = None

    try:
        analysis_path = (
            IMAGE_UPLOAD_FOLDER / f"{uuid4().hex}_analysis.png"
        )

        with Image.open(input_path) as source:
            if source.format != "PNG":
                raise ValueError("Only PNG images are supported.")

            source.convert("RGBA").save(analysis_path, format="PNG")

        statistics = analyze_image_lsb(analysis_path)

        statistics["notice"] = (
            "This is an educational statistical indicator only. "
            "It cannot prove that hidden data exists."
        )

        return jsonify({
            "message": "Image analysis completed.",
            "analysis": statistics
        }), 200

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    finally:
        if analysis_path is not None and analysis_path.exists():
            analysis_path.unlink()
@app.post("/api/v1/encode")
def encode_png():
    data = request.get_json(silent=True) or {}

    upload_id = data.get("upload_id", "")
    secret_message = data.get("message", "") 
    passphrase = data.get("passphrase", "")

    # A valid upload ID is the 32-character hexadecimal value created by uuid4().
    if not re.fullmatch(r"[a-f0-9]{32}", upload_id):
        return jsonify({"error": "Invalid upload ID."}), 400

    if not isinstance(secret_message, str) or len(secret_message) < 1:
        return jsonify({"error": "secret_message must be at least 1 character."}), 400

    if len(secret_message) > 1000:
        return jsonify({"error": "secret_message must be 1000 characters or fewer."}), 400

    input_path = IMAGE_UPLOAD_FOLDER / f"{upload_id}.png"

    if not input_path.exists():
        return jsonify({"error": "Uploaded image was not found."}), 404

    output_id = uuid4().hex
    output_path = IMAGE_OUTPUT_FOLDER / f"{output_id}.png"

    try:
        encrypted_payload = encrypt(secret_message.encode("utf-8"), passphrase)
        embed_image_matching(input_path, encrypted_payload, output_path)

        detection_result = analyze_image_lsb(output_path)

        report_id = uuid4().hex
        report_path = REPORT_FOLDER / f"{report_id}.pdf"

        create_experiment_report(
            output_path=report_path,
            carrier_type="PNG Image",
            operation="Embed Encrypted Message",
            result="Success",
            detection_result=detection_result,
        )

    except ValueError as error:
        if not isinstance(passphrase, str) or not passphrase:
            return jsonify({"error": "A passphrase is required."}), 400

    return jsonify({
        "message": "Message encoded successfully.",
        "output_id": output_id,
        "download_url": f"/api/v1/downloads/{output_id}",
        "report_url": f"/api/v1/reports/{report_id}"
    }), 201
@app.post("/api/v1/decode")
def decode_image():
    image_file = request.files.get("image")
    passphrase = request.form.get("passphrase", "")
    input_path = None

    if image_file is None or image_file.filename == "":
        return jsonify({"error": "Please select an encoded PNG image."}), 400

    if not image_file.filename.lower().endswith(".png"):
        return jsonify({"error": "Only PNG images are supported."}), 400

    if not passphrase:
        return jsonify({"error": "A passphrase is required."}), 400

    try:
        input_path = IMAGE_UPLOAD_FOLDER / f"{uuid4().hex}.png"
        image_file.save(input_path)

        with Image.open(input_path) as image:
            if image.format != "PNG":
                raise ValueError("Only valid PNG images are supported.")

        encrypted_payload = extract_image_matching(input_path)
        message = decrypt(encrypted_payload, passphrase).decode("utf-8")

        return jsonify({"message": message}), 200

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    except UnicodeDecodeError:
        return jsonify({"error": "The recovered message is not valid text."}), 400

    except Exception as error:
        print(error)
        return jsonify({"error": "Unable to extract the hidden message."}), 500

    finally:
        if input_path is not None and input_path.exists():
            input_path.unlink()
@app.get("/api/v1/downloads/<output_id>")
def download_image(output_id):
    if not re.fullmatch(r"[a-f0-9]{32}", output_id):
        return jsonify({"error": "Invalid image output ID."}), 400

    output_path = IMAGE_OUTPUT_FOLDER / f"{output_id}.png"

    if not output_path.exists():
        return jsonify({"error": "Encoded image was not found."}), 404

    return send_file(
        output_path,
        mimetype="image/png",
        as_attachment=True,
        download_name="encoded_image.png"
    )
@app.post("/api/v1/audio/uploads")
def upload_audio():
    audio_file = request.files.get("audio")

    if not audio_file or audio_file.filename == "":
        return jsonify({"error": "Please select a WAV file."}), 400

    audio_data = audio_file.read()

    try:
        with wave.open(BytesIO(audio_data), "rb") as wav_file:
            if wav_file.getsampwidth() != 2:
                return jsonify({
                    "error": "Only 16-bit WAV files are supported."
                }), 415

            if wav_file.getcomptype() != "NONE":
                return jsonify({
                    "error": "Only uncompressed WAV files are supported."
                }), 415

    except (wave.Error, EOFError):
        return jsonify({"error": "The file is not a valid WAV file."}), 415

    audio_id = uuid4().hex
    saved_path = AUDIO_UPLOAD_FOLDER / f"{audio_id}.wav"
    saved_path.write_bytes(audio_data)

    return jsonify({
        "message": "Audio uploaded successfully.",
        "audio_id": audio_id
    }), 201
@app.post("/api/v1/audio/analyze")
def analyze_audio():
    audio_file = request.files.get("audio")
    input_path = None

    if audio_file is None or audio_file.filename == "":
        return jsonify({"error": "Please select a WAV file."}), 400

    if not audio_file.filename.lower().endswith(".wav"):
        return jsonify({"error": "Only WAV files are supported."}), 400

    try:
        input_path = AUDIO_UPLOAD_FOLDER / f"{uuid4().hex}.wav"
        audio_file.save(input_path)

        statistics = analyze_audio_lsb(input_path)
        statistics["notice"] = (
            "This is an educational statistical indicator only. "
            "It cannot prove that hidden data exists."
        )

        return jsonify({
            "message": "Audio analysis completed.",
            "analysis": statistics
        }), 200

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    finally:
        if input_path is not None and input_path.exists():
            input_path.unlink()

@app.post("/api/v1/audio/encode")
def encode_audio():
    data = request.get_json(silent=True) or {}

    audio_id = data.get("audio_id", "")
    secret_message = data.get("message", "")
    passphrase = data.get("passphrase", "")

    if not re.fullmatch(r"[a-f0-9]{32}", audio_id):
        return jsonify({"error": "Invalid audio ID."}), 400

    if not isinstance(secret_message, str) or not secret_message.strip():
        return jsonify({"error": "Enter a message to embed."}), 400

    if not isinstance(passphrase, str) or len(passphrase) < 1:
        return jsonify({
            "error": "Use a passphrase with at least 1 characters."
        }), 400

    input_path = AUDIO_UPLOAD_FOLDER / f"{audio_id}.wav"

    if not input_path.exists():
        return jsonify({"error": "Uploaded audio was not found."}), 404

    output_id = uuid4().hex
    output_path = AUDIO_OUTPUT_FOLDER / f"{output_id}.wav"

    try:
        encrypted_payload = encrypt(secret_message.encode("utf-8"), passphrase)
        embed_audio(input_path, encrypted_payload, output_path)

        detection_result = analyze_audio_lsb(output_path)

        report_id = uuid4().hex
        report_path = REPORT_FOLDER / f"{report_id}.pdf"

        create_experiment_report(
            output_path=report_path,
            carrier_type="Wav Audio",
            operation="Embed Encrypted Message",
            result="Success",
            detection_result=detection_result,
        )

    except ValueError:
        if not isinstance(passphrase, str) or not passphrase:
            return jsonify({"error": "A passphrase is required."}), 400

    return jsonify({
        "message": "Message embedded successfully in audio.",
        "output_id": output_id,
        "download_url": f"/api/v1/audio/downloads/{output_id}",
        "report_url":f'/api/v1/reports/{report_id}'
    }), 201
@app.post("/api/v1/audio/decode")
def decode_audio():
    audio_file = request.files.get("audio")
    passphrase = request.form.get("passphrase", "").strip()
    input_path = None

    if audio_file is None or audio_file.filename == "":
        return jsonify({"error": "Please select an encoded WAV file."}), 400

    if not audio_file.filename.lower().endswith(".wav"):
        return jsonify({"error": "Only WAV files are supported."}), 400

    if not passphrase:
        return jsonify({"error": "A passphrase is required."}), 400

    try:
        input_path = AUDIO_UPLOAD_FOLDER / f"{uuid4().hex}.wav"
        audio_file.save(input_path)
        encrypted_payload = extract_audio(input_path)

        print("Extracted payload byte count:", len(encrypted_payload))
        print("First payload bytes:", encrypted_payload[:5])

        message = decrypt(encrypted_payload, passphrase).decode("utf-8")

        return jsonify({
            "message": message
        }), 200

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    except Exception as error:
        print(error)
        return jsonify({"error": "Unable to extract the hidden message."}), 500

    finally:
        if input_path is not None and input_path.exists():
            input_path.unlink()
@app.get("/api/v1/audio/downloads/<output_id>")
def download_encoded_audio(output_id):
    if not re.fullmatch(r"[a-f0-9]{32}", output_id):
        return jsonify({"error": "Invalid audio output ID."}), 400

    output_path = AUDIO_OUTPUT_FOLDER / f"{output_id}.wav"

    if not output_path.exists():
        return jsonify({"error": "Encoded audio was not found."}), 404

    return send_file(
        output_path,
        mimetype="audio/wav",
        as_attachment=True,
        download_name="encoded_audio.wav"
    )
@app.post("/api/v1/zero-width/encode")
def encode_zero_width():
    data = request.get_json(silent=True) or {}

    cover_text = data.get("cover_text", "")
    secret_message = data.get("message", "")
    passphrase = data.get("passphrase", "")

    if not isinstance(cover_text, str) or not cover_text.strip():
        return jsonify({"error": "Enter cover text."}), 400

    if not isinstance(secret_message, str) or not secret_message.strip():
        return jsonify({"error": "Enter a secret message."}), 400

    if len(secret_message) > 500:
        return jsonify({
            "error": "Message must be 500 characters or fewer."
        }), 400

    if not isinstance(passphrase, str) or len(passphrase) < 1:
        return jsonify({
            "error": "Use a passphrase with at least 1 character."
        }), 400

    output_id = uuid4().hex
    output_path = ZERO_WIDTH_OUTPUT_FOLDER / f"{output_id}.txt"

    try:
        encrypted_payload = encrypt(
            secret_message.encode("utf-8"),
            passphrase
        )

        embed_zero_width(
            cover_text,
            encrypted_payload,
            output_path
        )

        encoded_text = output_path.read_text(encoding="utf-8")

        detection_result = analyze_zero_width_text(encoded_text)

        report_id = uuid4().hex
        report_path = REPORT_FOLDER / f"{report_id}.pdf"

        create_experiment_report(
            output_path=report_path,
            carrier_type="Zero-Width Text",
            operation="Embed Encrypted Message",
            result="Success",
            detection_result=detection_result,
        )

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    return jsonify({
        "message": "Message embedded successfully.",
        "encoded_text": encoded_text,
        "download_url": f"/api/v1/zero-width/downloads/{output_id}",
        "report_url": f"/api/v1/reports/{report_id}"
    }), 201
@app.post("/api/v1/zero-width/analyze")
def analyze_zero_width():
    data = request.get_json(silent=True) or {}
    stego_text = data.get("stego_text", "")

    if not isinstance(stego_text, str) or not stego_text:
        return jsonify({"error": "Please enter or paste text to analyze."}), 400

    statistics = analyze_zero_width_text(stego_text)
    statistics["notice"] = (
        "This is an educational indicator only. "
        "Some programs remove zero-width characters."
    )

    return jsonify({
        "message": "Zero-width text analysis completed.",
        "analysis": statistics
    }), 200
@app.post("/api/v1/zero-width/decode")
def decode_zero_width():
    data = request.get_json(silent=True) or {}

    stego_text = data.get("encoded_text", "")
    passphrase = data.get("passphrase", "")

    if not isinstance(stego_text, str) or not stego_text:
        return jsonify({"error": "Paste encoded text to extract."}), 400

    if not isinstance(passphrase, str) or not passphrase:
        return jsonify({"error": "Enter the passphrase used for encoding."}), 400

    try:
        encrypted_payload = extract_zero_width(stego_text)
        message = decrypt(encrypted_payload, passphrase).decode("utf-8")

        return jsonify({
            "message": message
        }), 200

    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    except UnicodeDecodeError:
        return jsonify({"error": "The recovered message is not valid text."}), 400
@app.errorhandler(413)
def file_too_large(error):
    return jsonify({"error": "files must be 500 MB or smaller."}), 413
@app.get("/api/v1/reports/<report_id>")
def download_report(report_id):
    if not re.fullmatch(r"[a-f0-9]{32}", report_id):
        return jsonify({"error": "Invalid report ID."}), 400

    report_path = REPORT_FOLDER / f"{report_id}.pdf"

    if not report_path.exists():
        return jsonify({"error": "Report was not found."}), 404

    return send_file(
        report_path,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="steganography_technical_report.pdf"
    )

if __name__ == "__main__":
    app.run(debug=True)