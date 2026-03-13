
from flask import Flask, request, render_template, jsonify, send_file, redirect, url_for, flash
import spacy
from pymongo import MongoClient
from gridfs import GridFS
from bson import ObjectId
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Email
from werkzeug.security import generate_password_hash, check_password_hash
import fitz  # PyMuPDF

app = Flask(__name__)
app.config['SECRET_KEY'] = 'random_key'

login_manager = LoginManager(app)
login_manager.login_view = 'login'

MONGO_URI = "mongodb+srv://skillsync_user:skillsync123@skillsync.grjqtdq.mongodb.net/skillsync?retryWrites=true&w=majority&appName=SkillSync"

nlp = spacy.load("en_core_web_sm")

class User(UserMixin):
    def __init__(self, email, user_type):
        self.id = email
        self.user_type = user_type

@login_manager.user_loader
def load_user(email):
    client = MongoClient(MONGO_URI)
    db = client["login"]
    user_data = db.users.find_one({"email": email})
    if user_data:
        return User(email=user_data["email"], user_type=user_data["user_type"])

# === Forms ===

class LoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')

class RegistrationForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm Password', validators=[DataRequired(), EqualTo('password')])
    user_type = StringField('User Type (candidate or company)', validators=[DataRequired()])
    submit = SubmitField('Register')

# === Routes ===

@app.route('/login', methods=['GET', 'POST'])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        client = MongoClient(MONGO_URI)
        db = client["login"]
        user = db.users.find_one({"email": form.email.data})
        if user and check_password_hash(user['password'], form.password.data):
            user_obj = User(email=user["email"], user_type=user["user_type"])
            login_user(user_obj)
            return redirect(url_for('dashboard'))
        else:
            flash('Login Unsuccessful. Check credentials.', 'danger')
    return render_template('login.html', title='Login', form=form)

@app.route("/register", methods=['GET', 'POST'])
def register():
    form = RegistrationForm()
    if form.validate_on_submit():
        hashed_password = generate_password_hash(form.password.data)
        client = MongoClient(MONGO_URI)
        db = client["login"]
        db.users.insert_one({
            "email": form.email.data,
            "password": hashed_password,
            "user_type": form.user_type.data.lower()
        })
        return redirect(url_for('login'))
    return render_template('register.html', title='Register', form=form)

@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for('home'))

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/about')
def about():
    return render_template('about.html')

@app.route('/dashboard')
@login_required
def dashboard():
    if current_user.user_type == 'candidate':
        return redirect(url_for('upload_form'))
    elif current_user.user_type == 'company':
        return redirect(url_for('post_job'))
    return redirect(url_for('logout'))

@app.route('/upload_form')
@login_required
def upload_form():
    return render_template('upload.html')

# === NLP Helper ===

def extract_info(text):
    doc = nlp(text.lower())
    extracted = set()

    for chunk in doc.noun_chunks:
        if len(chunk.text) > 2:
            extracted.add(chunk.text.strip())

    for ent in doc.ents:
        if ent.label_ in ["SKILL", "ORG", "EDUCATION", "WORK_OF_ART", "PERSON"]:
            extracted.add(ent.text.strip())

    return list(extracted)

# === Resume Upload ===

@app.route("/upload", methods=["POST"])
@login_required
def upload():
    if current_user.user_type != 'candidate':
        return redirect(url_for('dashboard'))

    name = request.form["name"]
    email = request.form["email"]
    resume_file = request.files["resume"]

    client = MongoClient(MONGO_URI)
    db = client["candidates"]
    fs = GridFS(db)

    if resume_file:
        resume_file.seek(0)
        text = fitz.open(stream=resume_file.read(), filetype="pdf").get_page_text(0)
        resume_file.seek(0)
        extracted_info = extract_info(text)

        resume_id = fs.put(resume_file, filename=resume_file.filename)
        db["candidates"].insert_one({
            "name": name,
            "email": email,
            "resume_id": resume_id,
            "info": extracted_info
        })

        flash('Resume uploaded and analyzed!', 'resume')
        return redirect(url_for('matching_jobs'))

    flash('Upload failed.', 'resume')
    return redirect(url_for('upload_form'))

# === Job Posting ===

@app.route('/post_job', methods=['GET', 'POST'])
@login_required
def post_job():
    if current_user.user_type != 'company':
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        title = request.form.get('title')
        description = request.form.get('description')

        combined_text = f"{title} {description}"
        job_info = extract_info(combined_text)

        client = MongoClient(MONGO_URI)
        db = client['jobs']
        db['postings'].insert_one({
            "title": title,
            "description": description,
            "info": job_info
        })

        flash('Job posted successfully!', 'job')

    return render_template('post_job.html')

# === Job Matching ===

@app.route('/matching_jobs')
@login_required
def matching_jobs():
    if current_user.user_type != 'candidate':
        return redirect(url_for('dashboard'))

    client = MongoClient(MONGO_URI)
    db = client["candidates"]
    candidate = db["candidates"].find_one({"email": current_user.id})

    if not candidate:
        flash("Resume not found. Please upload.", "warning")
        return redirect(url_for('upload_form'))

    candidate_info = set(candidate.get("info", []))

    job_db = client["jobs"]
    jobs = list(job_db["postings"].find())

    matched_jobs = []
    for job in jobs:
        job_info = set(job.get("info", []))
        if candidate_info & job_info:
            matched_jobs.append(job)

    return render_template("matched_jobs.html", jobs=matched_jobs)

# === Resume Download ===

@app.route('/fetch_resume/<resume_id>')
def fetch_resume(resume_id):
    client = MongoClient(MONGO_URI)
    db = client["candidates"]
    fs = GridFS(db)
    resume_file = fs.get(ObjectId(resume_id))
    return send_file(resume_file, mimetype='application/pdf', as_attachment=True)

@app.route('/view_jobs')
def view_jobs():
    client = MongoClient(MONGO_URI)
    jobs = list(client["jobs"]["postings"].find())
    return render_template("view_jobs.html", jobs=jobs)

if __name__ == '__main__':
    app.run(debug=True)
