from flask import Flask, render_template, request, redirect, url_for, session, flash, make_response, jsonify
import cv2
import os
import time
import base64
import face_recognition
import gc
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime

app = Flask(__name__)
app.secret_key = 'your-very-secret-key-here'
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg'}
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB

def allowed_file(filename):
    """Check if the filename has an allowed extension"""
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']

# Database Configuration
def init_auth_db():
    conn = sqlite3.connect('databases/auth.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 username TEXT UNIQUE NOT NULL,
                 password TEXT NOT NULL,
                 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    conn.commit()
    conn.close()

def init_reports_db():
    conn = sqlite3.connect('databases/reports.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS reports
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 user_id INTEGER NOT NULL,
                 username TEXT NOT NULL,
                 match_confidence REAL NOT NULL,
                 image_data TEXT NOT NULL,
                 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    conn.commit()
    conn.close()

def get_auth_db():
    conn = sqlite3.connect('databases/auth.db')
    conn.row_factory = sqlite3.Row
    return conn

def get_reports_db():
    conn = sqlite3.connect('databases/reports.db')
    conn.row_factory = sqlite3.Row
    return conn

# Initialize databases
os.makedirs('databases', exist_ok=True)
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
init_auth_db()
init_reports_db()

# Authentication Routes
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        if len(username) < 4 or len(password) < 6:
            flash('Username must be at least 4 characters and password 6 characters', 'error')
            return redirect(url_for('register'))
        
        hashed_password = generate_password_hash(password)
        conn = get_auth_db()
        try:
            conn.execute("INSERT INTO users (username, password) VALUES (?, ?)",
                        (username, hashed_password))
            conn.commit()
            flash('Registration successful! Please login.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username already exists', 'error')
        finally:
            conn.close()
    
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        conn = get_auth_db()
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        conn.close()
        
        if user and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            session['username'] = user['username']
            flash('Login successful!', 'success')
            response = make_response(redirect(url_for('index')))
            response.set_cookie('justLoggedIn', 'true')
            return response
        else:
            flash('Invalid username or password', 'error')
    
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out', 'info')
    return redirect(url_for('login'))

# Main Application Routes
@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_reports_db()
    reports = conn.execute(
        "SELECT * FROM reports WHERE user_id = ? ORDER BY created_at DESC LIMIT 5",
        (session['user_id'],)
    ).fetchall()
    conn.close()
    
    return render_template('index.html', username=session['username'], reports=reports)

@app.route('/process', methods=['POST'])
def process():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    if 'first_face_file' not in request.files:
        flash('No file part', 'error')
        return redirect(request.url)
    
    file = request.files['first_face_file']
    if file.filename == '':
        flash('No selected file', 'error')
        return redirect(request.url)

    if not (file and allowed_file(file.filename)):
        flash('Invalid file type. Allowed: JPG, JPEG, PNG', 'error')
        return redirect(request.url)

    filename = secure_filename(file.filename)
    temp_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    cap = None
    
    try:
        file.save(temp_path)
        uploaded_img = face_recognition.load_image_file(temp_path)
        uploaded_encodings = face_recognition.face_encodings(uploaded_img)
        
        if not uploaded_encodings:
            return render_template('error.html', message="No face detected in uploaded image")
        
        uploaded_encoding = uploaded_encodings[0]
        
        # Face recognition process
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        if not cap.isOpened():
            return render_template('error.html', message="Camera initialization failed")
        
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        time.sleep(2)
        
        match_found = False
        start_time = time.time()
        timeout = 30
        img_str = None
        best_confidence = 0
        
        while time.time() - start_time < timeout:
            ret, frame = cap.read()
            if not ret:
                break
            
            frame = cv2.convertScaleAbs(frame, alpha=1.2, beta=20)
            display_frame = frame.copy()
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            
            face_locations = face_recognition.face_locations(frame_rgb)
            
            if face_locations:
                encodings = face_recognition.face_encodings(frame_rgb, face_locations)
                
                for i, encoding in enumerate(encodings):
                    face_distance = face_recognition.face_distance([uploaded_encoding], encoding)[0]
                    confidence = (1 - face_distance) * 100
                    
                    if confidence > best_confidence:
                        best_confidence = confidence
                    
                    if confidence > 60:
                        top, right, bottom, left = face_locations[i]
                        cv2.rectangle(display_frame, (left, top), (right, bottom), (0, 255, 0), 2)
                        cv2.putText(display_frame, f"MATCH: {confidence:.1f}%", 
                                   (left, top-10), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
                        
                        _, buffer = cv2.imencode('.jpg', display_frame)
                        img_str = base64.b64encode(buffer).decode('utf-8')
                        match_found = True
                        break
                
                if match_found:
                    break
        
        if match_found:
            # Save to reports database
            conn = get_reports_db()
            conn.execute(
                "INSERT INTO reports (user_id, username, match_confidence, image_data) VALUES (?, ?, ?, ?)",
                (session['user_id'], session['username'], best_confidence, img_str)
            )
            conn.commit()
            conn.close()
            
            return render_template('matched_image.html', 
                                matched_image=img_str,
                                confidence=f"{best_confidence:.1f}%")
        else:
            return render_template('no_match.html', 
                                message=f"No confident match found (best: {best_confidence:.1f}%)")
            
    except Exception as e:
        print(f"Error: {str(e)}")
        return render_template('error.html', message=f"System error: {str(e)}")
    finally:
        if cap is not None:
            cap.release()
        if os.path.exists(temp_path):
            os.remove(temp_path)
        cv2.destroyAllWindows()
        gc.collect()

@app.route('/reports')
def reports():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_reports_db()
    reports = conn.execute(
        "SELECT * FROM reports WHERE user_id = ? ORDER BY created_at DESC",
        (session['user_id'],)
    ).fetchall()
    conn.close()
    
    return render_template('reports.html', reports=reports)

@app.route('/delete_report/<int:report_id>', methods=['DELETE'])
def delete_report(report_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    
    conn = get_reports_db()
    try:
        report = conn.execute(
            "SELECT * FROM reports WHERE id = ? AND user_id = ?",
            (report_id, session['user_id'])
        ).fetchone()
        
        if not report:
            return jsonify({'success': False, 'error': 'Report not found'}), 404
            
        conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
        conn.commit()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        conn.close()

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)