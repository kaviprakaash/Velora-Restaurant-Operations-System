from flask import Flask, render_template, request, redirect, session, url_for
import sqlite3
from datetime import datetime
import os
import secrets
from werkzeug.security import generate_password_hash, check_password_hash
from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-insecure-key-change-me")
DB = os.environ.get("DATABASE_PATH", "database.db")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")
# If set (admin/staff/kitchen), new Google users are auto-created with this role.
GOOGLE_AUTO_PROVISION_ROLE = os.environ.get("GOOGLE_AUTO_PROVISION_ROLE", "").strip().lower()
# Auto-refresh interval (seconds) for live dashboards (admin, staff, kitchen).
DASHBOARD_REFRESH_SECONDS = 10

# Staff menu: section order (any other categories appear after these).
MENU_CATEGORY_ORDER = ["Chinese", "Indian", "Italian", "Drinks", "Desserts"]

# Extra stock rows for expanded menu (added if missing).
_EXTRA_STOCK = [("Rice", 100.0), ("Butter", 40.0)]

# Extra menu rows (added if missing): (name, price, category).
_EXTRA_MENU = [
    ("Spring Rolls", 180.0, "Chinese"),
    ("Fried Rice", 220.0, "Chinese"),
    ("Hot & Sour Soup", 140.0, "Chinese"),
    ("Schezwan Paneer", 300.0, "Chinese"),
    ("Chilli Chicken", 350.0, "Chinese"),
    ("Dal Makhani", 220.0, "Indian"),
    ("Garlic Naan", 90.0, "Indian"),
    ("Chicken Biryani", 450.0, "Indian"),
    ("Masala Dosa", 170.0, "Indian"),
    ("Gulab Jamun (2 pcs)", 130.0, "Indian"),
    ("Pasta Alfredo", 380.0, "Italian"),
    ("Garlic Bread", 160.0, "Italian"),
    ("Vegetable Lasagna", 440.0, "Italian"),
    ("Lemon Iced Tea", 95.0, "Drinks"),
    ("Fresh Lime Soda", 75.0, "Drinks"),
    ("Mango Lassi", 140.0, "Drinks"),
    ("Tiramisu", 330.0, "Desserts"),
    ("Ice Cream Sundae", 150.0, "Desserts"),
]

# Ingredient use per unit sold: (menu_name, stock_name, quantity_used).
_EXTRA_MENU_MAP = [
    ("Spring Rolls", "Vegetables", 0.15),
    ("Spring Rolls", "Oil", 0.08),
    ("Fried Rice", "Rice", 0.25),
    ("Fried Rice", "Vegetables", 0.15),
    ("Fried Rice", "Oil", 0.05),
    ("Hot & Sour Soup", "Vegetables", 0.2),
    ("Hot & Sour Soup", "Oil", 0.03),
    ("Schezwan Paneer", "Paneer", 0.18),
    ("Schezwan Paneer", "Oil", 0.06),
    ("Schezwan Paneer", "Vegetables", 0.1),
    ("Chilli Chicken", "Chicken", 0.22),
    ("Chilli Chicken", "Oil", 0.05),
    ("Chilli Chicken", "Vegetables", 0.12),
    ("Dal Makhani", "Vegetables", 0.2),
    ("Dal Makhani", "Butter", 0.08),
    ("Dal Makhani", "Oil", 0.03),
    ("Garlic Naan", "Flour", 0.12),
    ("Garlic Naan", "Butter", 0.05),
    ("Chicken Biryani", "Rice", 0.35),
    ("Chicken Biryani", "Chicken", 0.3),
    ("Chicken Biryani", "Oil", 0.05),
    ("Masala Dosa", "Flour", 0.15),
    ("Masala Dosa", "Oil", 0.08),
    ("Masala Dosa", "Vegetables", 0.1),
    ("Gulab Jamun (2 pcs)", "Milk", 0.15),
    ("Gulab Jamun (2 pcs)", "Sugar", 0.08),
    ("Gulab Jamun (2 pcs)", "Flour", 0.05),
    ("Pasta Alfredo", "Flour", 0.15),
    ("Pasta Alfredo", "Cheese", 0.12),
    ("Pasta Alfredo", "Milk", 0.15),
    ("Garlic Bread", "Flour", 0.1),
    ("Garlic Bread", "Butter", 0.06),
    ("Garlic Bread", "Cheese", 0.05),
    ("Vegetable Lasagna", "Flour", 0.15),
    ("Vegetable Lasagna", "Cheese", 0.2),
    ("Vegetable Lasagna", "Vegetables", 0.2),
    ("Lemon Iced Tea", "Sugar", 0.05),
    ("Lemon Iced Tea", "Soft Drink Syrup", 0.08),
    ("Fresh Lime Soda", "Sugar", 0.04),
    ("Fresh Lime Soda", "Soft Drink Syrup", 0.06),
    ("Mango Lassi", "Milk", 0.22),
    ("Mango Lassi", "Sugar", 0.06),
    ("Tiramisu", "Milk", 0.12),
    ("Tiramisu", "Sugar", 0.06),
    ("Tiramisu", "Coffee Powder", 0.03),
    ("Tiramisu", "Flour", 0.05),
    ("Ice Cream Sundae", "Milk", 0.18),
    ("Ice Cream Sundae", "Sugar", 0.07),
]

oauth = OAuth(app)
if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )


def _ensure_extended_menu(c):
    for name, qty in _EXTRA_STOCK:
        c.execute("SELECT 1 FROM stock WHERE item_name=?", (name,))
        if not c.fetchone():
            c.execute("INSERT INTO stock (item_name, quantity) VALUES (?,?)", (name, qty))

    for name, price, category in _EXTRA_MENU:
        c.execute("SELECT 1 FROM menu WHERE item_name=?", (name,))
        if c.fetchone():
            continue
        c.execute(
            "INSERT INTO menu (item_name, price, category) VALUES (?,?,?)",
            (name, price, category),
        )

    for mname, sname, qty_used in _EXTRA_MENU_MAP:
        c.execute("SELECT id FROM menu WHERE item_name=?", (mname,))
        row = c.fetchone()
        if not row:
            continue
        menu_id = row[0]
        c.execute("SELECT id FROM stock WHERE item_name=?", (sname,))
        srow = c.fetchone()
        if not srow:
            continue
        stock_id = srow[0]
        c.execute(
            "SELECT 1 FROM menu_stock_map WHERE menu_id=? AND stock_id=?",
            (menu_id, stock_id),
        )
        if c.fetchone():
            continue
        c.execute(
            "INSERT INTO menu_stock_map (menu_id, stock_id, quantity_used) VALUES (?,?,?)",
            (menu_id, stock_id, qty_used),
        )


def _sort_menu_categories(categorized):
    ordered = {}
    for cat in MENU_CATEGORY_ORDER:
        if cat in categorized:
            ordered[cat] = categorized[cat]
    for cat, items in categorized.items():
        if cat not in ordered:
            ordered[cat] = items
    return ordered


def _redirect_for_role(role):
    if role == "admin":
        return redirect("/admin_dashboard")
    if role == "staff":
        return redirect("/staff_dashboard")
    if role == "kitchen":
        return redirect("/kitchen_dashboard")
    return redirect("/")


# ---------------- DATABASE ---------------- #
def init_db():
    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute(
        "CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT, role TEXT)"
    )
    c.execute("CREATE TABLE IF NOT EXISTS menu(id INTEGER PRIMARY KEY, item_name TEXT, price REAL, category TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS tables(id INTEGER PRIMARY KEY, table_number INTEGER, status TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, table_number INTEGER, total REAL, status TEXT, time TEXT, payment_status TEXT DEFAULT 'Unpaid')")
    c.execute("CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY, order_id INTEGER, item_name TEXT, quantity INTEGER, price REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS stock(id INTEGER PRIMARY KEY, item_name TEXT UNIQUE, quantity REAL)")

    c.execute("""
    CREATE TABLE IF NOT EXISTS menu_stock_map(
        id INTEGER PRIMARY KEY,
        menu_id INTEGER,
        stock_id INTEGER,
        quantity_used REAL
    )
    """)

    # Ensure newer columns exist for Google OAuth logins.
    c.execute("PRAGMA table_info(users)")
    existing_cols = {row[1] for row in c.fetchall()}
    if "email" not in existing_cols:
        c.execute("ALTER TABLE users ADD COLUMN email TEXT")
    if "google_sub" not in existing_cols:
        c.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_unique ON users(email)")

    # INITIAL DATA
    c.execute("SELECT COUNT(*) FROM users")
    if c.fetchone()[0] == 0:

        users_seed = [
            ("admin", generate_password_hash("admin123"), "admin"),
            ("staff", generate_password_hash("staff123"), "staff"),
            ("kitchen", generate_password_hash("kitchen123"), "kitchen"),
        ]
        c.executemany(
            "INSERT INTO users (username, password, role) VALUES (?,?,?)",
            users_seed,
        )

        for i in range(1, 11):
            c.execute("INSERT INTO tables VALUES (NULL,?, 'Available')", (i,))

        menu_items = [
            ('Veg Noodles',200,'Chinese'),
            ('Chicken Manchurian',320,'Chinese'),
            ('Butter Chicken',380,'Indian'),
            ('Paneer Tikka',300,'Indian'),
            ('Margherita Pizza',400,'Italian'),
            ('Coke',50,'Drinks'),
            ('Cold Coffee',120,'Drinks'),
            ('Chocolate Brownie',180,'Desserts'),
            ('Cheesecake',250,'Desserts')
        ]
        c.executemany("INSERT INTO menu VALUES (NULL,?,?,?)", menu_items)

        stock_items = [
            ('Chicken',50),('Paneer',30),('Flour',100),
            ('Cheese',40),('Oil',50),('Vegetables',80),
            ('Sugar',30),('Milk',40),('Coffee Powder',20),
            ('Soft Drink Syrup',30)
        ]
        c.executemany("INSERT INTO stock VALUES (NULL,?,?)", stock_items)

    # ENSURE MAPPING EXISTS
    c.execute("SELECT COUNT(*) FROM menu_stock_map")
    if c.fetchone()[0] == 0:

        def mid(name):
            c.execute("SELECT id FROM menu WHERE item_name=?", (name,))
            return c.fetchone()[0]

        def sid(name):
            c.execute("SELECT id FROM stock WHERE item_name=?", (name,))
            return c.fetchone()[0]

        mapping = [
            (mid('Veg Noodles'), sid('Vegetables'), 0.2),
            (mid('Veg Noodles'), sid('Oil'), 0.05),
            (mid('Chicken Manchurian'), sid('Chicken'), 0.2),
            (mid('Butter Chicken'), sid('Chicken'), 0.25),
            (mid('Paneer Tikka'), sid('Paneer'), 0.2),
            (mid('Margherita Pizza'), sid('Flour'), 0.2),
            (mid('Margherita Pizza'), sid('Cheese'), 0.15),
            (mid('Cold Coffee'), sid('Milk'), 0.2),
            (mid('Cold Coffee'), sid('Coffee Powder'), 0.02),
            (mid('Coke'), sid('Soft Drink Syrup'), 0.1),
            (mid('Chocolate Brownie'), sid('Flour'), 0.1),
            (mid('Chocolate Brownie'), sid('Sugar'), 0.05)
        ]

        c.executemany("INSERT INTO menu_stock_map VALUES (NULL,?,?,?)", mapping)

    _ensure_extended_menu(c)

    conn.commit()
    conn.close()

# ---------------- STOCK CHECK ---------------- #
def is_item_available(c, menu_id, quantity):
    c.execute("SELECT stock_id, quantity_used FROM menu_stock_map WHERE menu_id=?", (menu_id,))
    ingredients = c.fetchall()

    # ✅ NO MAPPING → ALWAYS AVAILABLE
    if not ingredients:
        return True

    for sid, qty_used in ingredients:
        c.execute("SELECT quantity FROM stock WHERE id=?", (sid,))
        result = c.fetchone()

        # ❗ If stock row missing → treat as unavailable
        if not result:
            return False

        stock_qty = result[0]

        if stock_qty < (qty_used * quantity):
            return False

    return True

# ---------------- LOGIN ---------------- #
@app.route('/', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        u = request.form['username']
        p = request.form['password']

        conn = sqlite3.connect(DB)
        c = conn.cursor()
        c.execute("SELECT password, role FROM users WHERE username=?", (u,))
        row = c.fetchone()
        conn.close()

        if not row:
            return "Invalid username or password"

        stored_hash, role = row
        if not check_password_hash(stored_hash, p):
            return "Invalid username or password"

        session['role'] = role

        return _redirect_for_role(role)

    return render_template(
        "login.html",
        google_login_enabled=bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET),
        error=request.args.get("error"),
    )


@app.route("/login/google")
def login_google():
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        return redirect("/?error=Google+login+is+not+configured")

    redirect_uri = url_for("auth_google_callback", _external=True)
    return oauth.google.authorize_redirect(redirect_uri)


@app.route("/auth/google/callback")
def auth_google_callback():
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        return redirect("/?error=Google+login+is+not+configured")

    try:
        token = oauth.google.authorize_access_token()
    except Exception:
        return redirect("/?error=Google+authentication+failed")

    userinfo = token.get("userinfo", {})
    email = (userinfo.get("email") or "").strip().lower()
    google_sub = (userinfo.get("sub") or "").strip()
    email_verified = bool(userinfo.get("email_verified"))

    if not email or not google_sub or not email_verified:
        return redirect("/?error=Google+account+email+is+not+verified")

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("SELECT role FROM users WHERE email=?", (email,))
    row = c.fetchone()

    if not row:
        if GOOGLE_AUTO_PROVISION_ROLE not in {"admin", "staff", "kitchen"}:
            conn.close()
            return redirect("/?error=Your+Google+account+is+not+allowed")

        username = email
        random_password = generate_password_hash(secrets.token_urlsafe(32))
        c.execute(
            "INSERT OR IGNORE INTO users (username, password, role, email, google_sub) VALUES (?,?,?,?,?)",
            (username, random_password, GOOGLE_AUTO_PROVISION_ROLE, email, google_sub),
        )
        c.execute(
            "UPDATE users SET email=?, google_sub=? WHERE username=?",
            (email, google_sub, username),
        )
        conn.commit()
        role = GOOGLE_AUTO_PROVISION_ROLE
    else:
        role = row[0]
        c.execute(
            "UPDATE users SET google_sub=? WHERE email=?",
            (google_sub, email),
        )
        conn.commit()

    conn.close()
    session["role"] = role
    return _redirect_for_role(role)

@app.route('/logout')
def logout():
    session.clear()
    return redirect('/')

# ---------------- ADMIN ---------------- #
@app.route('/admin_dashboard')
def admin_dashboard():
    if session.get('role')!='admin':
        return redirect('/')

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("SELECT * FROM stock")
    stock = c.fetchall()

    c.execute("SELECT * FROM tables")
    tables = c.fetchall()

    c.execute("SELECT * FROM menu")
    menu = c.fetchall()

    c.execute("SELECT SUM(total) FROM orders")
    total_revenue = c.fetchone()[0] or 0

    today = datetime.now().strftime("%Y-%m-%d")
    c.execute("SELECT SUM(total) FROM orders WHERE time LIKE ?", (f"{today}%",))
    daily_revenue = c.fetchone()[0] or 0

    c.execute("""
        SELECT item_name, COUNT(*) FROM order_items
        GROUP BY item_name ORDER BY COUNT(*) DESC LIMIT 5
    """)
    top_items = c.fetchall()

    c.execute("""
        SELECT item_name, COUNT(*) FROM order_items
        GROUP BY item_name ORDER BY COUNT(*) ASC LIMIT 5
    """)
    least_items = c.fetchall()

    c.execute("""
        SELECT CAST(strftime('%H', time) AS INTEGER), COUNT(*)
        FROM orders WHERE time IS NOT NULL AND time != ''
        GROUP BY strftime('%H', time) ORDER BY COUNT(*) DESC LIMIT 5
    """)
    peak_hours = c.fetchall()

    conn.close()

    return render_template("admin_dashboard.html",
        stock=stock, tables=tables, menu=menu,
        total_revenue=total_revenue, daily_revenue=daily_revenue,
        top_items=top_items, least_items=least_items, peak_hours=peak_hours,
        refresh_seconds=DASHBOARD_REFRESH_SECONDS)

# ✅ ADD MENU + AUTO STOCK
@app.route('/add_menu', methods=['POST'])
def add_menu():
    if session.get('role') != 'admin':
        return redirect('/')

    name = request.form.get('name').strip()
    price = float(request.form.get('price'))
    category = request.form['category'].strip().title()
    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("INSERT INTO menu (item_name, price, category) VALUES (?,?,?)",
              (name, price, category))

    # AUTO STOCK ENTRY
    c.execute("INSERT OR IGNORE INTO stock (item_name, quantity) VALUES (?, 0)", (name,))

    conn.commit()
    conn.close()

    return redirect('/admin_dashboard')

# ---------------- ORDER HISTORY ---------------- #
@app.route('/order_history')
def order_history():
    if session.get('role') != 'admin':
        return redirect('/')

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("SELECT * FROM orders ORDER BY time DESC")
    orders = c.fetchall()

    history = []

    for o in orders:
        c.execute("SELECT item_name, quantity FROM order_items WHERE order_id=?", (o[0],))
        items = c.fetchall()

        history.append({
            'order': o,
            'items': items
        })

    conn.close()

    return render_template('order_history.html', history=history)

# ---------------- STAFF ---------------- #
@app.route('/staff_dashboard')
def staff_dashboard():
    if session.get('role')!='staff':
        return redirect('/')

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("SELECT * FROM menu ORDER BY category")
    menu_items = c.fetchall()

    categorized={}
    for item in menu_items:
        available = is_item_available(c,item[0],1)
        categorized.setdefault(item[3],[]).append({
            'id':item[0],'name':item[1],'price':item[2],'available':available
        })

    c.execute("SELECT * FROM tables")
    tables=c.fetchall()

    c.execute("SELECT * FROM orders WHERE status!='Served'")
    orders=c.fetchall()

    ready_order_ids = [o[0] for o in orders if o[3] == "Ready"]

    conn.close()

    menu_sorted = _sort_menu_categories(categorized)

    return render_template(
        "staff_dashboard.html",
        menu=menu_sorted,
        tables=tables,
        orders=orders,
        refresh_seconds=DASHBOARD_REFRESH_SECONDS,
        ready_order_ids=ready_order_ids,
    )

@app.route('/create_order', methods=['POST'])
def create_order():
    table_number=request.form['table_number']

    conn=sqlite3.connect(DB)
    c=conn.cursor()

    total=0
    items_list=[]

    c.execute("SELECT id,item_name,price FROM menu")
    menu_items=c.fetchall()

    for menu_id,name,price in menu_items:
        qty=request.form.get(f'qty_{menu_id}')

        if qty and int(qty)>0:
            qty=int(qty)

            if not is_item_available(c,menu_id,qty):
                conn.close()
                return f"Not enough stock for {name}"

            items_list.append((menu_id,name,qty,price))
            total+=qty*price

    if not items_list:
        conn.close()
        return "No items selected"

    # 🔥 SMART STOCK REDUCTION
    for menu_id,name,qty,price in items_list:

        c.execute("SELECT stock_id, quantity_used FROM menu_stock_map WHERE menu_id=?", (menu_id,))
        ingredients = c.fetchall()

        if ingredients:
            for sid, qty_used in ingredients:
                c.execute("UPDATE stock SET quantity = quantity - ? WHERE id=?",
                          (qty_used * qty, sid))
        else:
            c.execute("UPDATE stock SET quantity = quantity - ? WHERE item_name=?",
                      (qty, name))

    now=datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    c.execute("INSERT INTO orders (table_number,total,status,time) VALUES (?,?, 'Pending',?)",
              (table_number,total,now))

    oid=c.lastrowid

    for item in items_list:
        c.execute("INSERT INTO order_items (order_id,item_name,quantity,price) VALUES (?,?,?,?)",
                  (oid,item[1],item[2],item[3]))

    c.execute("UPDATE tables SET status='Occupied' WHERE table_number=?", (table_number,))

    conn.commit()
    conn.close()

    return redirect('/staff_dashboard')

# ---------------- BILL ---------------- #
@app.route('/bill/<int:oid>')
def bill(oid):
    conn=sqlite3.connect(DB)
    c=conn.cursor()

    c.execute("SELECT * FROM orders WHERE id=?", (oid,))
    order=c.fetchone()

    c.execute("SELECT item_name,quantity,price FROM order_items WHERE order_id=?", (oid,))
    items=c.fetchall()

    subtotal=sum(i[1]*i[2] for i in items)
    gst=round(subtotal*0.05,2)
    total=subtotal+gst

    conn.close()

    return render_template('bill.html',order=order,items=items,subtotal=subtotal,gst=gst,total=total)

@app.route('/pay/<int:oid>')
def pay(oid):
    conn=sqlite3.connect(DB)
    c=conn.cursor()

    c.execute("SELECT table_number FROM orders WHERE id=?", (oid,))
    tbl=c.fetchone()[0]

    c.execute("UPDATE orders SET status='Served',payment_status='Paid' WHERE id=?", (oid,))
    c.execute("UPDATE tables SET status='Available' WHERE table_number=?", (tbl,))

    conn.commit()
    conn.close()

    return redirect('/staff_dashboard')

# ---------------- KITCHEN ---------------- #
@app.route('/kitchen_dashboard')
def kitchen_dashboard():
    if session.get('role')!='kitchen':
        return redirect('/')

    conn=sqlite3.connect(DB)
    c=conn.cursor()

    c.execute("SELECT * FROM orders WHERE status IN ('Pending','Preparing','Ready')")
    orders=c.fetchall()

    full=[]
    for o in orders:
        c.execute("SELECT item_name,quantity FROM order_items WHERE order_id=?", (o[0],))
        items=c.fetchall()
        full.append({'order':o,'items':items})

    conn.close()

    return render_template(
        'kitchen_dashboard.html',
        orders=full,
        refresh_seconds=DASHBOARD_REFRESH_SECONDS,
    )

@app.route('/update_status/<int:oid>/<status>')
def update_status(oid,status):
    conn=sqlite3.connect(DB)
    c=conn.cursor()
    c.execute("UPDATE orders SET status=? WHERE id=?", (status.capitalize(),oid))
    conn.commit()
    conn.close()
    return redirect('/kitchen_dashboard')

@app.route('/update_stock', methods=['POST'])
def update_stock():
    if session.get('role') != 'admin':
        return redirect('/')

    item = request.form.get('item')
    quantity = float(request.form.get('quantity'))

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("""
        UPDATE stock 
        SET quantity=? 
        WHERE item_name=?
    """, (quantity, item))

    conn.commit()
    conn.close()

    return redirect('/admin_dashboard')

@app.route('/update_price', methods=['POST'])
def update_price():
    if session.get('role') != 'admin':
        return redirect('/')

    item_id = request.form.get('id')
    new_price = float(request.form.get('price'))

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("""
        UPDATE menu 
        SET price=? 
        WHERE id=?
    """, (new_price, item_id))

    conn.commit()
    conn.close()

    return redirect('/admin_dashboard')

@app.route('/delete_menu/<int:id>', methods=['POST'])
def delete_menu(id):
    if session.get('role') != 'admin':
        return redirect('/')

    conn = sqlite3.connect(DB)
    c = conn.cursor()

    c.execute("SELECT item_name FROM menu WHERE id=?", (id,))
    row = c.fetchone()

    if row:
        name = row[0]
        c.execute("DELETE FROM menu_stock_map WHERE menu_id=?", (id,))
        c.execute("DELETE FROM menu WHERE id=?", (id,))
        c.execute("DELETE FROM stock WHERE item_name=?", (name,))

    conn.commit()
    conn.close()

    return redirect('/admin_dashboard')

# ---------------- RUN ---------------- #
if __name__ == '__main__':
    init_db()
    app.run(debug=True)