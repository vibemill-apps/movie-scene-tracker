import os
import sqlite3
import hashlib
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, session, g
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-change-me')
DATABASE = 'sceneshare.db'

# ---------- DB helpers ----------
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(e):
    db = g.pop('db', None)
    if db is not None:
        db.close()

def init_db():
    db = get_db()
    db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            movie_title TEXT NOT NULL,
            scene_description TEXT,
            scene_timestamp TEXT,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            parent_id INTEGER DEFAULT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (post_id) REFERENCES posts(id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (parent_id) REFERENCES comments(id)
        );
        CREATE TABLE IF NOT EXISTS reactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            emoji TEXT NOT NULL DEFAULT '🔥',
            UNIQUE(post_id, user_id, emoji),
            FOREIGN KEY (post_id) REFERENCES posts(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        INSERT OR IGNORE INTO users (id, username, password_hash, display_name)
        VALUES (1, 'scene_king', ?, 'SceneKing'), (2, 'film_buff_42', ?, 'FilmBuff42'), (3, 'spoiler_alert', ?, 'SpoilerAlert');
    ''', [hashlib.sha256('pass1'.encode()).hexdigest(), hashlib.sha256('pass2'.encode()).hexdigest(), hashlib.sha256('pass3'.encode()).hexdigest()])
    # seed posts
    seed = [
        (1, 'Inception', 'The van falling in slow motion while the hotel flips', '00:45:23', 'Just realized how perfectly the zero-gravity fight mirrors the van drop. The tension is unreal.', datetime.now().isoformat()),
        (2, 'Spirited Away', 'No-Face sitting next to Chihiro on the train', '01:12:35', 'This scene is pure emotional therapy. The silence, the water reflections, the sunset.', datetime.now().isoformat()),
        (3, 'The Matrix', 'Neo dodging bullets in slow motion', '01:23:10', 'Still the coolest action scene ever shot. The way the camera arcs around him is pure magic.', datetime.now().isoformat()),
    ]
    db.executemany('INSERT OR IGNORE INTO posts (user_id, movie_title, scene_description, scene_timestamp, content, created_at) VALUES (?,?,?,?,?,?)', seed)
    db.commit()

# ---------- Simple blocklist ----------
BLOCKED_WORDS = {'kill yourself', 'racial slur', 'nazi', 'fuck you'}
def contains_blocked(text):
    t = text.lower()
    return any(b in t for b in BLOCKED_WORDS)

# ---------- Auth decorator ----------
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in first.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

# ---------- Routes ----------
@app.route('/')
def feed():
    db = get_db()
    posts = db.execute('''
        SELECT p.*, u.display_name, u.username,
            (SELECT COUNT(*) FROM reactions WHERE post_id = p.id) as reaction_count,
            (SELECT COUNT(*) FROM comments WHERE post_id = p.id) as comment_count
        FROM posts p JOIN users u ON p.user_id = u.id
        ORDER BY p.created_at DESC
    ''').fetchall()
    return render_template('feed.html', posts=posts)

@app.route('/posts/<int:post_id>')
def post_detail(post_id):
    db = get_db()
    post = db.execute('''
        SELECT p.*, u.display_name, u.username,
            (SELECT COUNT(*) FROM reactions WHERE post_id = p.id) as reaction_count
        FROM posts p JOIN users u ON p.user_id = u.id WHERE p.id = ?
    ''', (post_id,)).fetchone()
    if not post:
        flash('Post not found.', 'danger')
        return redirect(url_for('feed'))
    # threaded comments (simple flat for now; could add indentation in template)
    comments = db.execute('''
        SELECT c.*, u.display_name, u.username
        FROM comments c JOIN users u ON c.user_id = u.id
        WHERE c.post_id = ? ORDER BY c.created_at ASC
    ''', (post_id,)).fetchall()
    return render_template('post.html', post=post, comments=comments)

@app.route('/new', methods=['GET', 'POST'])
@login_required
def new_post():
    if request.method == 'POST':
        movie = request.form.get('movie_title', '').strip()
        scene_desc = request.form.get('scene_description', '').strip()
        timestamp = request.form.get('scene_timestamp', '').strip()
        content = request.form.get('content', '').strip()
        if not movie or not content:
            flash('Movie title and post content are required.', 'danger')
            return render_template('new_post.html')
        if contains_blocked(content) or contains_blocked(movie):
            flash('Your post contains inappropriate language and was blocked.', 'danger')
            return render_template('new_post.html')
        db = get_db()
        db.execute('INSERT INTO posts (user_id, movie_title, scene_description, scene_timestamp, content, created_at) VALUES (?,?,?,?,?,?)',
                   (session['user_id'], movie, scene_desc, timestamp, content, datetime.now().isoformat()))
        db.commit()
        flash('Scene posted!', 'success')
        return redirect(url_for('feed'))
    return render_template('new_post.html')

@app.route('/posts/<int:post_id>/comment', methods=['POST'])
@login_required
def add_comment(post_id):
    content = request.form.get('content', '').strip()
    parent_id = request.form.get('parent_id', None)
    if parent_id:
        parent_id = int(parent_id)
    if not content:
        flash('Comment cannot be empty.', 'danger')
        return redirect(url_for('post_detail', post_id=post_id))
    if contains_blocked(content):
        flash('Your comment contains inappropriate language and was blocked.', 'danger')
        return redirect(url_for('post_detail', post_id=post_id))
    db = get_db()
    db.execute('INSERT INTO comments (post_id, user_id, parent_id, content, created_at) VALUES (?,?,?,?,?)',
               (post_id, session['user_id'], parent_id, content, datetime.now().isoformat()))
    db.commit()
    flash('Comment added!', 'success')
    return redirect(url_for('post_detail', post_id=post_id))

@app.route('/posts/<int:post_id>/react', methods=['POST'])
@login_required
def add_reaction(post_id):
    emoji = request.form.get('emoji', '🔥')
    db = get_db()
    try:
        db.execute('INSERT INTO reactions (post_id, user_id, emoji) VALUES (?,?,?)',
                   (post_id, session['user_id'], emoji))
        db.commit()
        flash('Reaction added!', 'success')
    except sqlite3.IntegrityError:
        flash('You already reacted with that emoji.', 'info')
    return redirect(url_for('post_detail', post_id=post_id))

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        display_name = request.form.get('display_name', '').strip()
        if not username or not password or not display_name:
            flash('All fields required.', 'danger')
            return render_template('signup.html')
        if contains_blocked(username) or contains_blocked(display_name):
            flash('Username or display name contains blocked words.', 'danger')
            return render_template('signup.html')
        db = get_db()
        try:
            db.execute('INSERT INTO users (username, password_hash, display_name) VALUES (?,?,?)',
                       (username, hashlib.sha256(password.encode()).hexdigest(), display_name))
            db.commit()
            flash('Account created! Please log in.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username already taken.', 'danger')
    return render_template('signup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE username = ? AND password_hash = ?',
                          (username, hashlib.sha256(password.encode()).hexdigest())).fetchone()
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['display_name'] = user['display_name']
            flash('Logged in!', 'success')
            return redirect(url_for('feed'))
        flash('Invalid credentials.', 'danger')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out.', 'info')
    return redirect(url_for('feed'))

if __name__ == '__main__':
    with app.app_context():
        init_db()
    app.run(debug=True)
# tweak
# hmm
