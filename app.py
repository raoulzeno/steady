import os
from datetime import timedelta, timezone, datetime, time, date
from io import BytesIO
from PIL import Image, UnidentifiedImageError
from math import isfinite
from uuid import uuid4
from functools import wraps
from cachelib.file import FileSystemCache
from dotenv import load_dotenv
from flask import (
    Flask, g, redirect, render_template, request, session, url_for, flash
)
from flask_session import Session
from flask_wtf.csrf import CSRFProtect
from supabase import create_client
from measurements import calculate_muscle_mass, get_latest_metrics
from nutrition import get_time_range, calculate_calories_protein
from zoneinfo import ZoneInfo
from progress import get_recent_photos
from flask_wtf.csrf import CSRFProtect, CSRFError

load_dotenv()

app = Flask(__name__)
os.makedirs("instance/sessions", exist_ok=True)

app.config.update(
    SECRET_KEY=os.environ["FLASK_SECRET_KEY"],
    SESSION_TYPE="cachelib",
    SESSION_CACHELIB=FileSystemCache(
        cache_dir="instance/sessions",
        threshold=500
    ),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "true",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    SESSION_REFRESH_EACH_REQUEST=False,
)

Session(app)
CSRFProtect(app)

def get_weight_trend(days=30):
    local_tz = ZoneInfo("Europe/Zurich")
    now = datetime.now(local_tz)
    first_day = now.date() - timedelta(days=days - 1)
    start = datetime.combine(first_day, time.min, tzinfo=local_tz)

    start_iso = start.astimezone(timezone.utc).isoformat()
    end_iso = now.astimezone(timezone.utc).isoformat()

    response = (
        g.supabase.table("measurements")
        .select("measured_at, weight_kg")
        .gte("measured_at", start_iso)
        .lte("measured_at", end_iso)
        .order("measured_at")
        .execute()
    )

    points = [
        {"x": row["measured_at"], "y": float(row["weight_kg"])}
        for row in response.data
        if row["weight_kg"] is not None
    ]

    return {"points": points, "start": start_iso, "end": end_iso}

METRICS = {
    "weight" : {"label" : "Weight", "column" : "weight_kg", "unit" : "kg"},
    "waist" : {"label" : "Waist", "column": "waist_cm", "unit": "cm"},
    "body_fat": {"label": "Body Fat", "column": "body_fat_pct", "unit": "%"},
    "muscle": {"label": "Muscle", "column": "muscle_mass_kg", "unit": "kg"},
}

@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    app.logger.warning(
        "CSRF error on %s: %s",
        request.path,
        e.description
    )

    if request.endpoint == "login":
        if session.get("access_token") and session.get("refresh_token"):
            return redirect(url_for("overview"), code=303)

        return redirect(url_for("login"), code=303)

    return e.description, 400

def create_supabase_client():
    return create_client(
        os.environ["SUPABASE_URL"],
        os.environ["SUPABASE_PUBLISHABLE_KEY"],
    )

def authenticated_client():
    access_token = session.get("access_token")
    refresh_token = session.get("refresh_token")

    if not access_token or not refresh_token:
        return None

    client = create_supabase_client()

    try:
        auth = client.auth.set_session(
            access_token, refresh_token
        )

        if not auth.session:
            return None

        session["access_token"] = auth.session.access_token
        session["refresh_token"] = auth.session.refresh_token

        user_response = client.auth.get_user(
            auth.session.access_token
        )

        if not user_response.user:
            return None

        g.user = user_response.user
        return client

    except Exception:
        session.clear()
        return None

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        client = authenticated_client()

        if client is None:
            return redirect(url_for("login"))

        g.supabase = client

        if request.endpoint not in {"settings", "logout"}:

            response = (
                g.supabase.table("user_goals")
                .select("user_id")
                .eq("user_id", g.user.id)
                .limit(1)
                .execute()
            )

            if not response.data:
                return redirect(url_for("settings"))
            
        return view(*args, **kwargs)

    return wrapped


@app.get("/")
@login_required
def overview():

    # Measurements
    measurements_response = (
        g.supabase.table("measurements")
        .select(
            "measured_at, weight_kg, waist_cm, "
            "body_fat_pct, muscle_mass_kg"
        )
        .eq("user_id", g.user.id)
        .order("measured_at", desc=True)
        .limit(100)
        .execute()
    )

    measurements = measurements_response.data
    latest = get_latest_metrics(measurements)

    # Today's nutrition
    today = datetime.now(
        ZoneInfo("Europe/Zurich")
    ).date().isoformat()

    nutrition_response = (
        g.supabase.table("food_entries")
        .select("calories_kcal, protein_g")
        .eq("user_id", g.user.id)
        .eq("date", today)
        .execute()
    )

    nutrition_goals = (
        nutrition_response.data[0]
        if nutrition_response.data
        else None
    )

    current_calories, current_proteins = (
        calculate_calories_protein(
            nutrition_response.data
        )
    )

    # User goals
    goals_response = (
        g.supabase.table("user_goals")
        .select("daily_kcal_goal, daily_protein_goal")
        .eq("user_id", g.user.id)
        .limit(1)
        .execute()
    )

    goals = (
        goals_response.data[0]
        if goals_response.data
        else None
    )

    # User information
    display_name = (
        g.user.user_metadata or {}
    ).get("display_name")

    weight_trend = get_weight_trend()

    return render_template(
        "overview.html",
        display_name=display_name,
        latest=latest,
        measurements=measurements,
        current_calories=current_calories,
        current_proteins=current_proteins,
        nutrition_goals=goals,
        trend_points=weight_trend["points"],
        trend_start=weight_trend["start"],
        trend_end=weight_trend["end"],
    )


@app.post("/logout")
def logout():
    try:
        client = authenticated_client()
        if client:
            client.auth.sign_out()
    finally:
        session.clear()

    return redirect(url_for("login"))


@app.route("/upload_progress_photo", methods=["GET", "POST"])
@login_required
def upload_progress_photo():
    if request.method == "GET":
        return render_template("upload_progress_photo.html")

    photo = request.files.get("photo")
    if photo is None or not photo.filename:
        return "Please select a photo.", 400

    try:
        taken_on = date.fromisoformat(request.form.get("taken_on", ""))
    except ValueError:
        return "Please enter a valid date.", 400

    image_bytes = photo.read()
    formats = {
        "JPEG": ("jpg", "image/jpeg"),
        "PNG": ("png", "image/png"),
        "WEBP": ("webp", "image/webp"),
    }

    try:
        with Image.open(BytesIO(image_bytes)) as image:
            if image.format not in formats:
                return "Please upload a JPEG, PNG, or WebP photo.", 400
            extension, mime_type = formats[image.format]
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        return "The image could not be read.", 400

    storage_key = f"{g.user.id}/{uuid4()}.{extension}"
    bucket = g.supabase.storage.from_("progress-photos")
    bucket.upload(
        path=storage_key,
        file=image_bytes,
        file_options={"content-type": mime_type},
    )

    g.supabase.table("progress_photos").insert({
        "user_id": g.user.id,
        "taken_on": taken_on.isoformat(),
        "storage_key": storage_key,
    }).execute()

    return redirect(url_for("progress"))


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None

    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]

        client = create_supabase_client()

        try:
            response = client.auth.sign_in_with_password({
                "email": email,
                "password": password,
            })

            if not response.session:
                raise ValueError("No session returned")

            session.clear()
            session.permanent = True
            session["access_token"] = response.session.access_token
            session["refresh_token"] = response.session.refresh_token

            return redirect(url_for("overview"), code=303)

        except Exception:
            error = "Sign-in failed. Check your credentials or connection."

    return render_template("login.html", error=error), 200, {
        "Cache-Control": "no-store"
    }

@app.route("/signup", methods=["GET", "POST"])
def signup():
    error = None

    if request.method == "POST":
        if request.form["password"] != request.form["confirm-password"]:
            return render_template("signup.html", error="Passwords don't match."), 400

        email = request.form["email"]
        password = request.form["password"]
        name = request.form["name"]

        client = create_supabase_client()

        try:
            response = client.auth.sign_up({
                "email": email,
                "password": password,
                "options": {
                    "data": {
                        "display_name": name
                    }
                }
            })

            if response.session is None:
                flash(
                    "Check your email to confirm your account.",
                    "success"
                )
            else:
                flash(
                    "Account created! You can now sign in.",
                    "success"
                )
            return redirect(url_for("login"))


        except Exception as e:
            app.logger.exception("Signup failed")
            error = "Sign-up failed. Please try again."
            return render_template(
                "signup.html",
                error=error
            ), 400

    return render_template("signup.html", error=error)

@app.post("/nutrition/<user_id>/<entry_id>/delete")
@login_required
def delete_food_entry(entry_id, user_id):
    (
        g.supabase.table("food_entries")
        .delete()
        .eq("user_id", user_id)
        .eq("id", entry_id)
        .execute()
    )

    return redirect(url_for("nutrition"), code=303)


@app.route("/food-entry/new", methods=["GET", "POST"])
@login_required
def add_food_entry():
    today = datetime.now(
            ZoneInfo("Europe/Zurich")
        ).date()
     
    if request.method == "POST":
        try:
            name = request.form.get("label", "").strip()
            quantity = request.form.get("quantity_g", "").strip()
            calories = request.form.get("calories_kcal", "").strip()
            proteins = request.form.get("protein_g", "").strip()
            carbs = request.form.get("carbs_g", "").strip()
            fat = request.form.get("fat_g", "").strip()

            quantity = float(quantity) if quantity else None
            calories = float(calories) if calories else None
            proteins = float(proteins) if proteins else None
            carbs = float(carbs) if carbs else None
            fat = float(fat) if fat else None

            if name is None and quantity is None and calories is None and proteins is None:
                raise ValueError("Enter at least one food entry.")

            if any(
                value is not None and(
                    not isfinite(value) or value < 0
                )
                for value in (quantity, calories, proteins, carbs, fat)
            ):
                raise ValueError("Values must be positive.")

        except ValueError:
            return render_template(
                "add_food_entry.html",
                error="Please enter valid measurements."
            ), 400

        food_entry = {
            "user_id" : g.user.id,
            "date" : today,
            "quantity_g" : quantity,
            "calories_kcal" : calories * quantity/100,
            "protein_g" : proteins * quantity/100,
            "label" : name,
            "carbs_g" : carbs * quantity/100,
            "fat_g" : fat * quantity/100
        }

        g.supabase.table("food_entries").insert(
            food_entry
        ).execute()

        return redirect(url_for("nutrition"))
    return render_template("add_food_entry.html")

@app.route("/measurements/new", methods=["GET", "POST"])
@login_required
def add_measurement():

    if request.method == "POST":
        try:
            weight = request.form.get("weight_kg", "").strip()
            waist = request.form.get("waist_cm", "").strip()
            bodyfat = request.form.get("bodyfat", "").strip()

            weight = float(weight) if weight else None
            waist = float(waist) if waist else None
            bodyfat = float(bodyfat) if bodyfat else None

            if weight is None and waist is None:
                raise ValueError("Enter at least one measurement.")

            if any(
                value is not None and (
                    not isfinite(value) or value < 0
                )
                for value in (weight, waist)
            ):
                raise ValueError("Measurements must be positive.")

        except ValueError:
            return render_template(
                "add_measurement.html",
                error="Please enter valid measurements."
            ), 400

        muscle_mass = calculate_muscle_mass(weight, bodyfat)

        measurement = {
            "user_id": g.user.id,
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "weight_kg": weight,
            "waist_cm": waist,
            "body_fat_pct": bodyfat,
            "muscle_mass_kg": muscle_mass,
            "source": "manual",
        }

        g.supabase.table("measurements").insert(
            measurement
        ).execute()

        return redirect(url_for("overview"))

    return render_template("add_measurements.html")

@app.route("/nutrition", methods=["GET", "POST"])
@login_required
def nutrition():
    today = datetime.now(
        ZoneInfo("Europe/Zurich")
    ).date()

    start = today - timedelta(days=6)

    entry_response = (
        g.supabase.table("food_entries")
        .select("date, id, user_id, label, calories_kcal, protein_g")
        .eq("user_id", g.user.id)
        .gte("date", start.isoformat())
        .lte("date", today.isoformat())
        .execute()
    )

    print("ENTRIES FROM SUPABASE:", entry_response.data)

    goal_response = (
        g.supabase.table("user_goals")
        .select("daily_kcal_goal")
        .eq("user_id", g.user.id)
        .execute()
    )

    goal_calories = (
    goal_response.data[0]["daily_kcal_goal"]
    if goal_response.data
    else None
)


    entries_by_date = {
        (start + timedelta(days=i)).isoformat(): []
        for i in range(7)
    }

    for entry in entry_response.data:
        entries_by_date[entry["date"]].append(entry)

    days = [
        {
            "date": date,
            "entries": entries,
            "total_kcal": sum(
                e["calories_kcal"] for e in entries
            ),
        }
        for date, entries in entries_by_date.items()
    ]
    return render_template("nutrition.html", days=days, goal_calories=goal_calories)

@app.route("/progress", methods=["GET", "POST"])
@login_required
def progress():
    photo_response = (
        g.supabase.table("progress_photos")
        .select("*")
        .order("taken_on", desc=True)
        .limit(3)
        .execute()
    )

    photos = photo_response.data[::1]
    bucket = g.supabase.storage.from_("progress-photos")

    for photo in photos:
        signed = bucket.create_signed_url(photo["storage_key"], 600)
        photo["url"] = signed["signedURL"]

    metric = request.args.get("metric", "weight")
    if metric not in METRICS:
        metric = "weight"

    days = request.args.get("days", default=30, type=int)
    if days not in (7, 30, 90):
        days = 30

    selected = METRICS[metric]
    column = selected["column"]

    now = datetime.now(ZoneInfo("Europe/Zurich"))
    first_day = now.date() - timedelta(days=days - 1)
    start = datetime.combine(first_day, time.min, tzinfo=now.tzinfo)

    response = (
        g.supabase.table("measurements")
        .select(f"measured_at, {column}")
        .gte("measured_at", start.isoformat())
        .lte("measured_at", now.isoformat())
        .order("measured_at")
        .execute()
    )

    points = [
        {"x": row["measured_at"], "y": float(row[column])}
        for row in response.data
        if row[column] is not None
    ]

    trend = {
    "metric": metric,
    "label": selected["label"],
    "unit": selected["unit"],
    "days": days,
    "start": start.isoformat(),
    "end": now.isoformat(),
    "points": points,
}

    

    return render_template("progress.html", photo_list=photos, metrics=METRICS, trend=trend)

@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():

    if request.method == "POST":
        try:
            calories = int(request.form["daily_kcal_goal"])

            protein_input = request.form.get(
                "daily_protein_goal", ""
            ).strip()

            protein = int(protein_input) if protein_input else None

            if calories <= 0 or (
                protein is not None and protein <= 0
            ):
                raise ValueError("Goals must be positive.")

        except (ValueError, KeyError):
            flash("Please enter valid goals.", "error")
            return redirect(url_for("settings"))

        g.supabase.table("user_goals").upsert(
            {
                "user_id" : g.user.id,
                "daily_kcal_goal" : calories,
                "daily_protein_goal" : protein,
                "updated_at" : datetime.now(timezone.utc).isoformat(),
            }
        ).execute()

        flash("Goals saved successfully!", "success")
        return redirect(url_for("overview"))

    response = (
        g.supabase.table("user_goals")
        .select("daily_kcal_goal, daily_protein_goal")
        .eq("user_id", g.user.id)
        .execute()
    )


    return render_template("settings.html", goals=response.data, user=g.user)


@app.route("/workout", methods=["GET", "POST"])
@login_required
def workout():
    return render_template("workout.html")