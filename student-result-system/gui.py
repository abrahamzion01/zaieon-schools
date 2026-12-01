import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk
from pathlib import Path
import secrets
import sqlite3


import authentication
import database
import gui_data

BASE_DIR = Path(__file__).resolve().parent
LOGO_PATH = BASE_DIR / "assets" / "zaieon-schools-logo.png"


# -------------------- COLOURS --------------------

NAVY = "#14213D"
NAVY_LIGHT = "#1E3157"
BLUE = "#3B82F6"
BLUE_LIGHT = "#EAF2FF"
PURPLE = "#8B5CF6"
GREEN = "#16A34A"
ORANGE = "#F59E0B"
RED = "#EF4444"
BG = "#F4F7FB"
WHITE = "#FFFFFF"
DARK = "#172033"
MUTED = "#718096"
BORDER = "#E5EAF2"
# -------------------- TYPOGRAPHY --------------------

FONT_FAMILY = "Segoe UI"

FONT_SMALL = (FONT_FAMILY, 9)
FONT_NORMAL = (FONT_FAMILY, 10)
FONT_MEDIUM = (FONT_FAMILY, 11)
FONT_SUBHEADING = (FONT_FAMILY, 13, "bold")
FONT_HEADING = (FONT_FAMILY, 20, "bold")
FONT_TITLE = (FONT_FAMILY, 24, "bold")

# -------------------- MAIN WINDOW --------------------

root = tk.Tk()
root.title("ZAIEON Schools | School Management")
root.geometry("1600x900")
root.minsize(1050, 680)
root.configure(bg=BG)

style = ttk.Style()
style.theme_use("clam")
style.configure(
    "Treeview",
    background=WHITE,
    foreground=DARK,
    fieldbackground=WHITE,
    rowheight=42,
    borderwidth=0,
    font=FONT_NORMAL,
)
style.configure(
    "Treeview.Heading",
    background="#F0F4FA",
    foreground=NAVY,
    relief="flat",
    font=FONT_SMALL + ("bold",),
    padding=(12, 14),
)
style.map(
    "Treeview",
    background=[("selected", BLUE_LIGHT)],
    foreground=[("selected", NAVY)],
)
style.configure("Vertical.TScrollbar", background="#DCE4EF", troughcolor=WHITE)


# -------------------- APP LAYOUT --------------------

sidebar = tk.Frame(root, bg=NAVY, width=238)
sidebar.pack(side="left", fill="y")
sidebar.pack_propagate(False)

main_area = tk.Frame(root, bg=BG)
main_area.pack(side="right", fill="both", expand=True)

topbar = tk.Frame(main_area, bg=WHITE, height=72)
topbar.pack(side="top", fill="x")
topbar.pack_propagate(False)

# Scrollable main content area
page_container = tk.Frame(main_area, bg=BG)
page_container.pack(fill="both", expand=True)

page_canvas = tk.Canvas(
    page_container,
    bg=BG,
    highlightthickness=0
)

page_scrollbar = ttk.Scrollbar(
    page_container,
    orient="vertical",
    command=page_canvas.yview
)

page_canvas.configure(yscrollcommand=page_scrollbar.set)

page_scrollbar.pack(side="right", fill="y")
page_canvas.pack(side="left", fill="both", expand=True)

page_area = tk.Frame(page_canvas, bg=BG)

page_window = page_canvas.create_window(
    (0, 0),
    window=page_area,
    anchor="nw"
)


def update_scroll_region(event):
    page_canvas.configure(
        scrollregion=page_canvas.bbox("all")
    )


def resize_page_area(event):
    page_canvas.itemconfigure(
        page_window,
        width=event.width
    )


page_area.bind("<Configure>", update_scroll_region)
page_canvas.bind("<Configure>", resize_page_area)


def scroll_page(event):
    page_canvas.yview_scroll(
        int(-1 * (event.delta / 120)),
        "units"
    )


page_canvas.bind_all("<MouseWheel>", scroll_page)


# -------------------- SHARED HELPERS --------------------

def clear_page():
    for widget in page_area.winfo_children():
        widget.destroy()


def validate_student_name(name):
    """Simple local validation for full names."""
    cleaned = name.strip()
    return bool(cleaned) and any(character.isalpha() for character in cleaned)


# Active workspace (school + current year) resolved at login for admin/teacher.
current_workspace = None


def resolve_workspace(user):
    """Load the account's school workspace into the desktop client."""
    global current_workspace
    current_workspace = (
        gui_data.resolve_workspace(user["id"], user["role"])
        if user["role"] in ("admin", "teacher") else None
    )
    return current_workspace


def current_default_term_id():
    """Most recent term in the active workspace (used by read-only pages)."""
    if not current_workspace or not current_workspace.get("terms"):
        return None
    return current_workspace["terms"][-1]["id"]


def find_student(registration):
    """Locate a student record in the active workspace by registration number."""
    if current_workspace is None:
        return None
    return gui_data.result_for_registration(
        current_workspace, current_default_term_id(), registration
    )


def scored_results():
    """Scored term results (rows with a computed average) for read-only pages."""
    if current_workspace is None or current_default_term_id() is None:
        return []
    return [
        row for row in gui_data.results_view(
            current_workspace, current_default_term_id()
        )
        if row.get("average") is not None
    ]


def make_button(parent, text, command, primary=True, width=None):
    return tk.Button(
        parent,
        text=text,
        command=command,
        width=width,
        font=("Segoe UI", 10, "bold"),
        bg=BLUE if primary else WHITE,
        fg=WHITE if primary else DARK,
        activebackground="#2563EB" if primary else BLUE_LIGHT,
        activeforeground=WHITE if primary else NAVY,
        relief="flat",
        bd=0,
        padx=18,
        pady=11,
        cursor="hand2",
    )


def make_card(parent, title, value, accent, note):
    card = tk.Frame(
        parent,
        bg=WHITE,
        highlightbackground=BORDER,
        highlightthickness=1,
        padx=22,
        pady=20,
    )

    # Accent colour at the top
    tk.Frame(
        card,
        bg=accent,
        height=5
    ).pack(fill="x", side="top")

    # Card title
    tk.Label(
        card,
        text=title.upper(),
        bg=WHITE,
        fg=MUTED,
        font=FONT_SMALL + ("bold",),
    ).pack(anchor="w", pady=(15, 9))

    # Main statistic
    tk.Label(
        card,
        text=str(value),
        bg=WHITE,
        fg=NAVY,
        font=FONT_TITLE,
    ).pack(anchor="w")

    # Supporting description
    tk.Label(
        card,
        text=note,
        bg=WHITE,
        fg=MUTED,
        font=FONT_NORMAL,
    ).pack(anchor="w", pady=(7, 0))

    return card


def page_heading(title, subtitle):
    heading = tk.Frame(page_area, bg=BG)
    heading.pack(fill="x", padx=30, pady=(25, 20))
    tk.Label(
        heading, text=title, bg=BG, fg=DARK,
        font=("Segoe UI", 23, "bold")
    ).pack(anchor="w")
    tk.Label(
        heading, text=subtitle, bg=BG, fg=MUTED,
        font=("Segoe UI", 10)
    ).pack(anchor="w", pady=(5, 0))


def section_title(parent, title, subtitle=None):
    tk.Label(
        parent, text=title, bg=WHITE, fg=DARK,
        font=("Segoe UI", 14, "bold")
    ).pack(anchor="w")
    if subtitle:
        tk.Label(
            parent, text=subtitle, bg=WHITE, fg=MUTED,
            font=("Segoe UI", 9)
        ).pack(anchor="w", pady=(4, 12))


def add_labeled_entry(parent, label, placeholder=None):
    wrapper = tk.Frame(parent, bg=WHITE)
    wrapper.pack(fill="x", pady=8)
    tk.Label(
        wrapper, text=label, bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(0, 6))
    entry = ttk.Entry(wrapper, font=("Segoe UI", 11))
    entry.pack(fill="x", ipady=7)
    return entry


def show_result_window(student):
    window = tk.Toplevel(root)
    window.title("Student Result")
    window.geometry("480x570")
    window.configure(bg=BG)
    window.transient(root)

    banner = tk.Frame(window, bg=NAVY, padx=25, pady=22)
    banner.pack(fill="x")
    tk.Label(
        banner, text="STUDENT RESULT", bg=NAVY, fg=WHITE,
        font=("Segoe UI", 17, "bold")
    ).pack(anchor="w")
    tk.Label(
        banner, text=student.get("name", ""), bg=NAVY, fg="#C7D7F2",
        font=("Segoe UI", 10)
    ).pack(anchor="w", pady=(5, 0))

    body = tk.Frame(window, bg=WHITE, padx=25, pady=22)
    body.pack(fill="both", expand=True, padx=18, pady=18)

    tk.Label(
        body, text=f"Registration number: {student.get('reg_no', '')}",
        bg=WHITE, fg=MUTED, font=("Segoe UI", 10)
    ).pack(anchor="w", pady=(0, 15))

    if student.get("average") is None:
        tk.Label(
            body, text="Scores have not been entered yet.",
            bg=WHITE, fg=ORANGE, font=("Segoe UI", 11, "bold")
        ).pack(anchor="w", pady=15)
        return

    for subject in sorted(student.get("subjects", {})):
        score = student.get("subjects", {}).get(subject, "-")
        row = tk.Frame(body, bg="#F7F9FC", padx=12, pady=10)
        row.pack(fill="x", pady=4)
        tk.Label(
            row, text=subject, bg="#F7F9FC", fg=DARK,
            font=("Segoe UI", 10)
        ).pack(side="left")
        tk.Label(
            row, text=str(score), bg="#F7F9FC", fg=NAVY,
            font=("Segoe UI", 10, "bold")
        ).pack(side="right")

    tk.Frame(body, bg=BORDER, height=1).pack(fill="x", pady=14)
    total = student.get("total", 0)
    tk.Label(
        body, text=f"Total score: {total:g}" if total is not None else "Total score: -",
        bg=WHITE, fg=DARK, font=("Segoe UI", 11)
    ).pack(anchor="w", pady=4)
    tk.Label(
        body, text=f"Average: {student['average']:.2f}%",
        bg=WHITE, fg=BLUE, font=("Segoe UI", 15, "bold")
    ).pack(anchor="w", pady=6)
    grade = student.get("grade")
    if grade is None and student.get("average") is not None:
        grade = database.calculate_grade(student["average"])
    tk.Label(
        body, text=f"Grade: {grade or '-'}",
        bg=WHITE, fg=GREEN, font=("Segoe UI", 22, "bold")
    ).pack(anchor="w", pady=5)


# -------------------- DASHBOARD --------------------

def show_dashboard():
    set_active_nav("Dashboard")
    clear_page()
    page_heading("Dashboard", "Here's an overview of your student records and academic results.")

    summary = None
    if current_workspace is not None:
        summary = database.get_school_dashboard_summary(
            current_workspace["school_id"],
            current_workspace["academic_year_id"],
        )
    total = summary["total_students"] if summary else 0
    results_entered = summary["results_entered"] if summary else 0
    highest = (summary["highest_average"] or 0) if summary else 0
    lowest = (summary["lowest_average"] or 0) if summary else 0

    cards = tk.Frame(page_area, bg=BG)
    cards.pack(fill="x", padx=24)
    card_data = [
        ("Total students", total, BLUE, "Registered students"),
        ("Results entered", results_entered, GREEN, "Students with scores"),
        ("Highest average", f"{highest:.2f}%", PURPLE, "Top class average"),
        ("Lowest average", f"{lowest:.2f}%", ORANGE, "Lowest class average"),
    ]
    for title, value, colour, note in card_data:
        card = make_card(cards, title, value, colour, note)
        card.pack(side="left", fill="both", expand=True, padx=6)

    lower = tk.Frame(page_area, bg=BG)
    lower.pack(fill="both", expand=True, padx=30, pady=22)

    recent_panel = tk.Frame(
        lower, bg=WHITE, padx=18, pady=18,
        highlightbackground=BORDER, highlightthickness=1
    )
    recent_panel.pack(side="left", fill="both", expand=True, padx=(0, 12))
    section_title(recent_panel, "Recently registered students",
                  "A quick view of the latest student records")

    columns = ("name", "registration", "average", "grade")
    table = ttk.Treeview(recent_panel, columns=columns, show="headings", height=9)
    for col, label, width in [
        ("name", "STUDENT NAME", 220),
        ("registration", "REGISTRATION NUMBER", 150),
        ("average", "AVERAGE", 100),
        ("grade", "GRADE", 70),
    ]:
        table.heading(col, text=label)
        table.column(col, width=width, anchor="w" if col == "name" else "center")
    recent = summary["recent_students"] if summary else []
    for student in recent:
        average = student.get("average")
        grade = (
            database.calculate_grade(average)
            if average is not None else None
        )
        table.insert(
            "", "end",
            values=(
                student.get("name", ""),
                student.get("reg_no", ""),
                f"{average:.2f}%" if average is not None else "Pending",
                grade or "-",
            ),
        )
    table.pack(fill="both", expand=True)

    quick_panel = tk.Frame(
        lower, bg=WHITE, width=230, padx=18, pady=18,
        highlightbackground=BORDER, highlightthickness=1
    )
    quick_panel.pack(side="right", fill="y")
    quick_panel.pack_propagate(False)
    section_title(quick_panel, "Quick actions", "Common tasks")
    for label, command in [
        ("＋  Register student", show_register_page),
        ("✎  Enter scores", show_scores_page),
        ("▤  View all results", show_results_page),
        ("⌕  Search student", show_search_page),
        ("🔐  Create student account", show_create_student_account_page),
    ]:
        tk.Button(
            quick_panel, text=label, command=command,
            anchor="w", bg="#F5F8FE", fg=NAVY,
            activebackground=BLUE_LIGHT, relief="flat", bd=0,
            font=("Segoe UI", 10, "bold"), padx=12, pady=13,
            cursor="hand2"
        ).pack(fill="x", pady=6)


# -------------------- REGISTER STUDENT --------------------

def show_register_page():
    set_active_nav("Register Student")
    clear_page()
    page_heading("Register student", "Add a new student to the system.")

    panel = tk.Frame(
        page_area, bg=WHITE, padx=28, pady=25,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)

    section_title(panel, "Student information",
                  "Enter the student's name and unique registration number.")

    name_entry = add_labeled_entry(panel, "Full name")
    registration_entry = add_labeled_entry(panel, "Registration number")

    class_label = tk.Label(
        panel,
        text="Class",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 10, "bold")
    )
    class_label.pack(anchor="w", pady=(12, 5))

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Set up your school and current academic year before registering "
            "students. Use the web application's school setup first.",
            parent=root,
        )
        show_dashboard()
        return
    workspace_classes = gui_data.get_classes(current_workspace)
    school_classes = [
        school_class["name"] for school_class in workspace_classes
    ]
    class_ids = {
        school_class["name"]: school_class["id"]
        for school_class in workspace_classes
    }

    class_dropdown = ttk.Combobox(
        panel,
        values=school_classes,
        state="readonly",
        font=("Segoe UI", 10)
    )
    class_dropdown.pack(fill="x", pady=(0, 10))
    class_dropdown.set("Select class")
    username_entry = add_labeled_entry(panel, "Student username")

    def save_student():
        name = name_entry.get().strip()
        registration = registration_entry.get().strip()
        student_class = class_dropdown.get()
        username = username_entry.get().strip()
        temporary_password = secrets.token_urlsafe(9)

        if not name or not registration or not username or student_class == "Select class":
            messagebox.showerror(
                "Missing information",
                "Please complete all fields.",
                parent=root
            )
            return
        if not validate_student_name(name):
            messagebox.showerror("Invalid name", "Please enter a valid student name.", parent=root)
            return
        if gui_data.registration_exists(current_workspace, registration):
            messagebox.showerror("Duplicate record", "That registration number already exists.", parent=root)
            return

        user_id = gui_data.register_student(
            current_workspace, username, temporary_password, registration,
            name, class_ids[student_class],
        )

        if user_id is None:
            messagebox.showerror(
                "Account creation failed",
                "This username may already exist, or the registration number may already be linked to another account.",
                parent=root
            )
            return

        messagebox.showinfo(
            "Student registered successfully",
            f"Student: {name}\n"
            f"Registration Number: {registration}\n"
            f"Username: {username}\n"
            f"Temporary Password: {temporary_password}\n\n"
            "Please securely share these login details with the student.",
            parent=root
        )

        show_dashboard()
    actions = tk.Frame(panel, bg=WHITE)
    actions.pack(fill="x", pady=(20, 0))
    make_button(actions, "Save student", save_student).pack(side="left")
    make_button(actions, "Cancel", show_dashboard, primary=False).pack(side="left", padx=10)


# -------------------- ENTER SCORES --------------------

def show_create_student_account_page():
    set_active_nav("Dashboard")
    clear_page()
    page_heading(
        "Create student account",
        "Create login credentials for an already registered student."
    )

    panel = tk.Frame(
        page_area, bg=WHITE, padx=28, pady=25,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)

    section_title(
        panel,
        "Student login details",
        "Use the student's existing registration number."
    )

    registration_entry = add_labeled_entry(
        panel, "Registration number"
    )

    username_entry = add_labeled_entry(
        panel, "Username"
    )

    password_entry = add_labeled_entry(
        panel, "Password"
    )
    password_entry.configure(show="*")

    def create_account():
        registration = registration_entry.get().strip()
        username = username_entry.get().strip()
        password = password_entry.get()

        if not registration or not username or not password:
            messagebox.showerror(
                "Missing information",
                "Please fill in all fields.",
                parent=root
            )
            return

        matches = (
            database.search_students(current_workspace["school_id"], registration)
            if current_workspace else []
        )
        student = next(
            (match for match in matches
             if match["reg_no"].casefold() == registration.casefold()),
            None,
        )

        if student is None:
            messagebox.showerror(
                "Student not found",
                "No student has this registration number.",
                parent=root
            )
            return

        registered = authentication.register_user(
            username,
            password,
            "student",
            registration
        )

        if not registered:
            messagebox.showerror(
                "Registration failed",
                "Account creation failed. Check that the username "
                "is available and the password has at least 8 characters.",
                parent=root
            )
            return

        messagebox.showinfo(
            "Success",
            f"Login account created for {student['name']}.",
            parent=root
        )

        show_dashboard()

    actions = tk.Frame(panel, bg=WHITE)
    actions.pack(fill="x", pady=(20, 0))

    make_button(
        actions, "Create account", create_account
    ).pack(side="left")

    make_button(
        actions, "Cancel", show_dashboard, primary=False
    ).pack(side="left", padx=10)


def show_scores_page():
    set_active_nav("Enter Scores")
    clear_page()
    page_heading("Enter student scores", "Record subject scores and calculate the student's result.")

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Set up your school and current academic year before entering scores.",
            parent=root,
        )
        show_dashboard()
        return

    workspace_classes = gui_data.get_classes(current_workspace)
    classes = [school_class["name"] for school_class in workspace_classes]
    class_ids = {
        school_class["name"]: school_class["id"]
        for school_class in workspace_classes
    }
    terms = current_workspace.get("terms") or []
    term_options = [term["name"] for term in terms]
    term_ids = {term["name"]: term["id"] for term in terms}

    panel = tk.Frame(
        page_area, bg=WHITE, padx=28, pady=25,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)
    section_title(panel, "Score information", "Scores must be numbers between 0 and 100.")

    tk.Label(
        panel, text="Class", bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(12, 5))
    class_dropdown = ttk.Combobox(
        panel, values=classes, state="readonly", font=("Segoe UI", 10)
    )
    class_dropdown.pack(fill="x", pady=(0, 10))
    class_dropdown.set("Select class")

    tk.Label(
        panel, text="Term", bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(8, 4))
    term_dropdown = ttk.Combobox(
        panel, values=term_options, state="readonly", font=("Segoe UI", 10)
    )
    term_dropdown.pack(fill="x", pady=(0, 10))
    term_dropdown.set(term_options[0] if len(term_options) == 1 else "Select term")

    registration_entry = add_labeled_entry(panel, "Registration number")

    subject_frame = tk.Frame(panel, bg=WHITE)
    subject_frame.pack(fill="x", pady=(8, 0))
    section_title(subject_frame, "Subject scores", "Pick a class, then load its offered subjects.")

    score_entries = {}

    def load_subjects():
        if class_dropdown.get() not in classes:
            messagebox.showwarning(
                "Select class", "Please select a class first.", parent=root
            )
            return
        for widget in subject_frame.winfo_children():
            widget.destroy()
        score_entries.clear()
        offered = database.get_school_class_subjects(
            current_workspace["school_id"], class_ids[class_dropdown.get()]
        )
        subjects = offered or ["Mathematics", "English", "Biology"]
        for subject in subjects:
            score_entries[subject] = add_labeled_entry(
                subject_frame, f"{subject} score"
            )

    def save_scores():
        registration = registration_entry.get().strip()
        selected_class = class_dropdown.get()
        selected_term = term_dropdown.get()
        if not registration:
            messagebox.showerror(
                "Missing information", "Enter a registration number.", parent=root
            )
            return
        if selected_class not in classes:
            messagebox.showerror("Invalid class", "Select a class.", parent=root)
            return
        if not score_entries or selected_term not in term_options:
            messagebox.showerror(
                "Missing selection",
                "Load the class subjects and select a term.",
                parent=root,
            )
            return

        scores = {}
        for subject, entry in score_entries.items():
            try:
                score = float(entry.get())
            except ValueError:
                messagebox.showerror(
                    "Invalid score", f"Enter a number for {subject}.", parent=root
                )
                return
            if not 0 <= score <= 100:
                messagebox.showerror(
                    "Invalid score", f"{subject} must be between 0 and 100.",
                    parent=root,
                )
                return
            scores[subject] = score

        try:
            gui_data.save_scores(
                current_workspace, term_ids[selected_term], registration,
                scores, current_user["id"],
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            messagebox.showerror(
                "Unable to save scores",
                str(error) or "The scores could not be saved.",
                parent=root,
            )
            return
        messagebox.showinfo("Success", "Student scores saved successfully.", parent=root)
        show_dashboard()

    make_button(subject_frame, "Load subjects", load_subjects).pack(anchor="w", pady=(10, 0))

    actions = tk.Frame(panel, bg=WHITE)
    actions.pack(fill="x", pady=(20, 0))
    make_button(actions, "Save scores", save_scores).pack(side="left")
    make_button(actions, "Cancel", show_dashboard, primary=False).pack(side="left", padx=10)


# -------------------- ALL RESULTS --------------------

def show_results_page():
    set_active_nav("View All Results")
    clear_page()
    page_heading("Student results", "Browse scores, totals, averages and grades for all students.")

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Set up your school and current academic year before viewing results.",
            parent=root,
        )
        show_dashboard()
        return

    terms = current_workspace.get("terms") or []
    term_options = [term["name"] for term in terms]
    term_ids = {term["name"]: term["id"] for term in terms}

    panel = tk.Frame(
        page_area, bg=WHITE, padx=18, pady=18,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(fill="both", expand=True, padx=30, pady=5)

    term_row = tk.Frame(panel, bg=WHITE)
    term_row.pack(fill="x", pady=(0, 12))
    tk.Label(
        term_row, text="Term: ", bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(side="left")
    term_dropdown = ttk.Combobox(
        term_row, values=term_options, state="readonly", font=("Segoe UI", 10)
    )
    term_dropdown.pack(side="left", padx=(4, 0))
    term_dropdown.set(term_options[-1] if term_options else "Select term")

    table = ttk.Treeview(panel, show="headings")
    y_scroll = ttk.Scrollbar(panel, orient="vertical", command=table.yview)
    x_scroll = ttk.Scrollbar(panel, orient="horizontal", command=table.xview)
    table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
    table.pack(side="top", fill="both", expand=True)
    y_scroll.pack(side="right", fill="y")
    x_scroll.pack(side="bottom", fill="x")

    def load_results():
        selected_term = term_dropdown.get()
        if selected_term not in term_options:
            messagebox.showwarning("Select term", "Please select a term.", parent=root)
            return

        results = gui_data.results_view(current_workspace, term_ids[selected_term])
        subjects = []
        for row in results:
            for subject in row.get("subjects", {}):
                if subject not in subjects:
                    subjects.append(subject)
        subjects.sort(key=str.casefold)

        table.configure(
            columns=("name", "registration") + tuple(subjects)
            + ("total", "average", "grade")
        )
        table.heading("name", text="STUDENT")
        table.column("name", width=160, anchor="w")
        table.heading("registration", text="REGISTRATION NO.")
        table.column("registration", width=130)
        for subject in subjects:
            table.heading(subject, text=subject)
            table.column(subject, width=100, anchor="center")
        table.heading("total", text="TOTAL")
        table.column("total", width=90, anchor="center")
        table.heading("average", text="AVERAGE")
        table.column("average", width=90, anchor="center")
        table.heading("grade", text="GRADE")
        table.column("grade", width=70, anchor="center")

        for item in table.get_children():
            table.delete(item)
        for row in results:
            subjects_map = row.get("subjects", {})
            values = (
                row.get("name", ""),
                row.get("reg_no", ""),
                *(subjects_map.get(subject, "-") for subject in subjects),
                row.get("total", "-"),
                f"{row['average']:.2f}%" if row.get("average") is not None else "Pending",
                row.get("grade") or "-",
            )
            table.insert("", "end", values=values)

    make_button(panel, "Load results", load_results).pack(anchor="w", pady=(10, 0))
    load_results()


# -------------------- SEARCH STUDENT --------------------

def show_search_page():
    set_active_nav("Search Student")
    clear_page()
    page_heading("Search student", "Find a student using their registration number.")

    panel = tk.Frame(
        page_area, bg=WHITE, padx=28, pady=25,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)
    section_title(panel, "Student lookup", "Enter the registration number to view the student's result.")

    registration_entry = add_labeled_entry(panel, "Registration number")

    def search():
        registration = registration_entry.get().strip()
        if not registration:
            messagebox.showerror("Missing information", "Enter a registration number.", parent=root)
            return
        student = find_student(registration)
        if student is None:
            messagebox.showerror("Not found", "No student matches that registration number.", parent=root)
            return
        show_result_window(student)

    actions = tk.Frame(panel, bg=WHITE)
    actions.pack(fill="x", pady=(20, 0))
    make_button(actions, "Search student", search).pack(side="left")


# -------------------- PERFORMERS --------------------

def show_performer(best=True):
    scored = scored_results()
    if not scored:
        messagebox.showinfo("No results", "There are no student results to compare yet.", parent=root)
        return

    student = (
        max(scored, key=lambda item: item["average"])
        if best else min(scored, key=lambda item: item["average"])
    )
    set_active_nav("Best Performer" if best else "Lowest Performer")
    clear_page()
    title = "Best performing student" if best else "Lowest performing student"
    page_heading(title, "Performance is based on the average score across all subjects.")

    panel = tk.Frame(
        page_area, bg=WHITE, padx=30, pady=28,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)

    accent = GREEN if best else ORANGE
    tk.Label(
        panel, text="TOP PERFORMANCE" if best else "PERFORMANCE SUMMARY",
        bg=WHITE, fg=accent, font=("Segoe UI", 10, "bold")
    ).pack(anchor="w")
    tk.Label(
        panel, text=student["name"], bg=WHITE, fg=DARK,
        font=("Segoe UI", 23, "bold")
    ).pack(anchor="w", pady=(10, 4))
    tk.Label(
        panel, text=f"Registration number: {student['reg_no']}",
        bg=WHITE, fg=MUTED, font=("Segoe UI", 10)
    ).pack(anchor="w")
    tk.Label(
        panel, text=f"{student['average']:.2f}%",
        bg=WHITE, fg=accent, font=("Segoe UI", 34, "bold")
    ).pack(anchor="w", pady=(20, 3))
    tk.Label(
        panel, text=f"Grade {student.get('grade', '-')}",
        bg=WHITE, fg=DARK, font=("Segoe UI", 12, "bold")
    ).pack(anchor="w")
    make_button(panel, "View full result", lambda: show_result_window(student)).pack(anchor="w", pady=(22, 0))



def show_teacher_classes_admin():
    clear_page()

    page_heading(
        "Teacher Classes",
        "Assign teachers to their classes for the current academic year."
    )

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Set up your school and current academic year before assigning teachers.",
            parent=root,
        )
        show_dashboard()
        return

    teacher_options = {
        teacher["username"]: teacher["id"]
        for teacher in database.get_teachers_for_school(
            current_workspace["school_id"]
        )
    }
    workspace_classes = gui_data.get_classes(current_workspace)
    class_ids = {
        school_class["name"]: school_class["id"]
        for school_class in workspace_classes
    }

    panel = tk.Frame(page_area, bg=WHITE, padx=25, pady=25)
    panel.pack(fill="x", padx=30, pady=15)

    tk.Label(
        panel, text="Select Teacher",
        bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(0, 6))

    teacher_var = tk.StringVar()
    teacher_dropdown = ttk.Combobox(
        panel,
        textvariable=teacher_var,
        values=list(teacher_options.keys()),
        state="readonly",
        font=("Segoe UI", 10)
    )
    teacher_dropdown.pack(fill="x", pady=(0, 15))

    tk.Label(
        panel, text="Select Class",
        bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(0, 6))

    class_var = tk.StringVar()
    class_dropdown = ttk.Combobox(
        panel,
        textvariable=class_var,
        values=list(class_ids.keys()),
        state="readonly",
        font=("Segoe UI", 10)
    )
    class_dropdown.pack(fill="x", pady=(0, 18))

    def assign_class():
        teacher_name = teacher_var.get()
        class_name = class_var.get()

        if not teacher_name or not class_name:
            messagebox.showwarning(
                "Missing Information",
                "Please select a teacher and a class."
            )
            return

        try:
            gui_data.assign_teacher_to_class(
                current_workspace, teacher_options[teacher_name],
                class_ids[class_name],
            )
        except sqlite3.IntegrityError:
            messagebox.showwarning(
                "Already Assigned",
                "This teacher already has this class assigned for the current year."
            )
        except ValueError as error:
            messagebox.showwarning("Assignment failed", str(error))
        else:
            messagebox.showinfo(
                "Success",
                f"{class_name} assigned to {teacher_name}."
            )
            refresh_assignments()

    make_button(
        panel, "Assign Class", assign_class
    ).pack(anchor="w")

    assignments_panel = tk.Frame(
        page_area, bg=WHITE, padx=25, pady=20
    )
    assignments_panel.pack(
        fill="both", expand=True, padx=30, pady=10
    )

    section_title(
        assignments_panel,
        "Current Teacher Assignments"
    )

    assignment_list = tk.Listbox(
        assignments_panel,
        font=("Segoe UI", 10),
        height=10,
        relief="flat",
        bg="#F7F9FC"
    )
    assignment_list.pack(fill="both", expand=True, pady=10)

    def refresh_assignments():
        assignment_list.delete(0, tk.END)

        rows = gui_data.teacher_assignments(current_workspace)

        for row in rows:
            assignment_list.insert(
                tk.END,
                f"{row['username']}  —  {row['class_name']}"
            )

        if not rows:
            assignment_list.insert(
                tk.END, "No teacher classes assigned yet."
            )

    refresh_assignments()



# -------------------- SIDEBAR --------------------

nav_buttons = {}


def set_active_nav(active):
    for label, button in nav_buttons.items():
        if label == active:
            button.configure(bg=NAVY_LIGHT, fg=WHITE)
        else:
            button.configure(bg=NAVY, fg="#C7D2E5")


def add_nav_button(label, icon, command):

    button = tk.Button(
        sidebar,
        text=f"{icon}   {label}",
        command=command,
        anchor="w",
        bg=NAVY,
        fg="#C7D2E5",
        activebackground=NAVY_LIGHT,
        activeforeground=WHITE,
        relief="flat",
        bd=0,
        font=("Segoe UI", 10, "bold"),
        padx=22,
        pady=14,
        cursor="hand2",
    )
    button.pack(fill="x", padx=10, pady=3)
    nav_buttons[label] = button


# Brand area
brand = tk.Frame(sidebar, bg=NAVY, padx=22, pady=28)
brand.pack(fill="x")
tk.Label(
    brand, text="ZAIEON", bg=NAVY, fg=WHITE,
    font=("Segoe UI", 22, "bold")
).pack(anchor="w")
tk.Label(
    brand, text="STUDENT RESULT PORTAL", bg=NAVY, fg="#9FB4D8",
    font=("Segoe UI", 8, "bold")
).pack(anchor="w", pady=(4, 0))

tk.Label(
    sidebar, text="MAIN MENU", bg=NAVY, fg="#8196BA",
    font=("Segoe UI", 8, "bold")
).pack(anchor="w", padx=24, pady=(20, 10))

add_nav_button("Dashboard", "▦", show_dashboard)
add_nav_button("Register Student", "＋", show_register_page)
add_nav_button("Enter Scores", "✎", show_scores_page)
add_nav_button("View All Results", "▤", show_results_page)
add_nav_button("Search Student", "⌕", show_search_page)
add_nav_button(
    "Teacher Classes",
    "👨‍🏫",
    show_teacher_classes_admin
)

tk.Label(
    sidebar, text="PERFORMANCE", bg=NAVY, fg="#8196BA",
    font=("Segoe UI", 8, "bold")
).pack(anchor="w", padx=24, pady=(24, 10))
add_nav_button("Best Performer", "★", lambda: show_performer(True))
add_nav_button("Lowest Performer", "☆", lambda: show_performer(False))

footer = tk.Frame(sidebar, bg=NAVY, padx=22, pady=20)
footer.pack(side="bottom", fill="x")
tk.Frame(footer, bg="#34476A", height=1).pack(fill="x", pady=(0, 14))
tk.Label(
    footer, text="ZAIEON Schools", bg=NAVY, fg=WHITE,
    font=("Segoe UI", 9, "bold")
).pack(anchor="w")
tk.Label(
    footer, text="Student Result Management  •  v2.1",
    bg=NAVY, fg="#9FB4D8", font=("Segoe UI", 8)
).pack(anchor="w", pady=(4, 0))


# -------------------- TOP BAR --------------------

top_left = tk.Frame(topbar, bg=WHITE)
top_left.pack(side="left", fill="y", padx=30)
tk.Label(
    top_left, text="Academic workspace", bg=WHITE, fg=DARK,
    font=("Segoe UI", 11, "bold")
).pack(anchor="w", pady=(15, 0))
tk.Label(
    top_left, text="Student records and performance overview",
    bg=WHITE, fg=MUTED, font=("Segoe UI", 8)
).pack(anchor="w", pady=(2, 0))

top_right = tk.Frame(topbar, bg=WHITE)
top_right.pack(side="right", padx=28)
tk.Label(
    top_right, text="ADMINISTRATOR", bg=WHITE, fg=NAVY,
    font=("Segoe UI", 9, "bold")
).pack(side="left", padx=(0, 10))
avatar = tk.Label(
    top_right, text="A", bg=BLUE_LIGHT, fg=BLUE,
    font=("Segoe UI", 11, "bold"), width=3, height=1
)
avatar.pack(side="right", pady=17)


# -------------------- AUTHENTICATION AND ROLE DASHBOARDS --------------------

current_user = None


def update_topbar_user(user):
    for widget in top_right.winfo_children():
        widget.destroy()

    role = user["role"].upper()

    tk.Label(
        top_right,
        text=role,
        bg=WHITE,
        fg=NAVY,
        font=("Segoe UI", 9, "bold")
    ).pack(side="left", padx=10)

    tk.Button(
        top_right,
        text="Logout",
        command=logout,
        bg=BLUE_LIGHT,
        fg=BLUE,
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=14,
        pady=8,
        cursor="hand2"
    ).pack(side="right")


def show_student_dashboard(user):
    clear_page()

    portal = database.get_student_portal_context(user["id"])
    profile = portal.get("profile") or {}
    current_enrollment = portal.get("current_enrollment") or {}
    attendance_summary = portal.get("attendance_summary") or {}

    page_heading(
        "Student Dashboard",
        f"Welcome, {profile.get('name') or user['username']}! Here is your school overview."
    )

    tk.Label(
        page_area,
        text="STUDENT PORTAL",
        bg=BG,
        fg=BLUE,
        font=("Segoe UI", 11, "bold")
    ).pack(anchor="w", padx=30, pady=15)

    cards = tk.Frame(page_area, bg=BG)
    cards.pack(fill="x", padx=24, pady=(0, 10))
    make_card(
        cards, "Student ID", profile.get("reg_no") or user["username"],
        BLUE, "Your registered account"
    ).pack(side="left", fill="both", expand=True, padx=6)
    make_card(
        cards, "Current Class",
        current_enrollment.get("class_name") or "—",
        GREEN, "Your class this year"
    ).pack(side="left", fill="both", expand=True, padx=6)
    make_card(
        cards, "Attendance Rate",
        f"{attendance_summary['attendance_rate']:.1f}%"
        if attendance_summary.get("attendance_rate") is not None else "—",
        ORANGE, "Marked days on record"
    ).pack(side="left", fill="both", expand=True, padx=6)

    tk.Label(
        page_area,
        text="Quick Actions",
        bg=BG,
        fg=DARK,
        font=("Segoe UI", 15, "bold")
    ).pack(anchor="w", padx=30, pady=(25, 10))

    tk.Button(
        page_area,
        text="View My Results",
        command=lambda: show_my_results(user),
        bg=GREEN,
        fg=WHITE,
        font=("Segoe UI", 10, "bold"),
        relief="flat",
        padx=20,
        pady=12
    ).pack(anchor="w", padx=30, pady=8)


def show_my_results(user):
    portal = database.get_student_portal_context(user["id"])

    if portal.get("profile") is None:
        messagebox.showerror(
            "Student record not found",
            "Your account is not linked to a student record.",
            parent=root
        )
        return

    term_results = portal.get("term_results") or []

    if not term_results:
        messagebox.showinfo(
            "No results",
            "No results have been recorded for your account yet.",
            parent=root
        )
        return

    latest = term_results[0]
    student = {
        "name": portal["profile"]["name"],
        "reg_no": portal["reg_no"],
        "subjects": {
            item["name"]: item["score"]
            for item in latest.get("subjects", [])
        },
        "total": latest.get("total"),
        "average": latest.get("average"),
        "grade": (
            database.calculate_grade(latest["average"])
            if latest.get("average") is not None else None
        ),
    }

    show_result_window(student)


def show_change_password_page(user):
    clear_page()

    page_heading(
        "Change Your Password",
        "Please create a new password before accessing your student dashboard."
    )

    panel = tk.Frame(
        page_area,
        bg=WHITE,
        padx=28,
        pady=25,
        highlightbackground=BORDER,
        highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)

    section_title(
        panel,
        "Set a new password",
        "Your new password must contain at least 8 characters."
    )

    new_password_entry = add_labeled_entry(
        panel,
        "New password"
    )
    new_password_entry.configure(show="*")

    confirm_password_entry = add_labeled_entry(
        panel,
        "Confirm new password"
    )
    confirm_password_entry.configure(show="*")

    def save_new_password():
        new_password = new_password_entry.get()
        confirm_password = confirm_password_entry.get()

        if not new_password or not confirm_password:
            messagebox.showerror(
                "Missing information",
                "Please complete both password fields.",
                parent=root
            )
            return

        if len(new_password) < 8:
            messagebox.showerror(
                "Weak password",
                "Your password must contain at least 8 characters.",
                parent=root
            )
            return

        if new_password != confirm_password:
            messagebox.showerror(
                "Password mismatch",
                "The passwords do not match.",
                parent=root
            )
            return

        changed = authentication.change_password(
            user["id"],
            new_password
        )

        if not changed:
            messagebox.showerror(
                "Password update failed",
                "Unable to update your password. Please try again.",
                parent=root
            )
            return

        user["must_change_password"] = 0

        messagebox.showinfo(
            "Password updated",
            "Your password has been changed successfully.",
            parent=root
        )

        show_student_dashboard(user)

    actions = tk.Frame(panel, bg=WHITE)
    actions.pack(fill="x", pady=(20, 0))

    make_button(
        actions,
        "Save new password",
        save_new_password
    ).pack(side="left")


def show_teacher_scores_page(user):
    clear_page()

    page_heading(
        "Enter Student Scores",
        "Record scores only for students in your assigned classes."
    )

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Your school has not set a current academic year yet.",
            parent=root,
        )
        show_teacher_dashboard(user)
        return

    assigned_ids, assigned_classes = gui_data.teacher_class_ids(
        current_workspace, user["id"]
    )
    class_ids = dict(zip(assigned_classes, assigned_ids))

    tk.Button(
        page_area,
        text="← Back to Dashboard",
        command=lambda: show_teacher_dashboard(user),
        bg=WHITE,
        fg=NAVY,
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        cursor="hand2"
    ).pack(anchor="w", padx=30, pady=10)

    if not assigned_classes:
        messagebox.showinfo(
            "No assigned classes",
            "You have not been assigned to any class yet.",
            parent=root
        )
        return

    panel = tk.Frame(
        page_area, bg=WHITE, padx=28, pady=25,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(anchor="nw", fill="x", padx=30, pady=5)

    section_title(
        panel,
        "Score information",
        "Select your assigned class, term, and enter the student's registration number."
    )

    class_dropdown = ttk.Combobox(
        panel,
        values=assigned_classes,
        state="readonly",
        font=("Segoe UI", 10)
    )
    class_dropdown.pack(fill="x", pady=(0, 15))
    class_dropdown.set("Select class")

    terms = current_workspace.get("terms") or []
    term_options = [term["name"] for term in terms]
    term_ids = {term["name"]: term["id"] for term in terms}
    term_dropdown = ttk.Combobox(
        panel, values=term_options, state="readonly", font=("Segoe UI", 10)
    )
    term_dropdown.pack(fill="x", pady=(0, 15))
    term_dropdown.set(term_options[0] if len(term_options) == 1 else "Select term")

    registration_entry = add_labeled_entry(
        panel,
        "Registration number"
    )

    subject_frame = tk.Frame(panel, bg=WHITE)
    subject_frame.pack(fill="x", pady=(8, 0))
    section_title(subject_frame, "Subject scores", "Pick a class, then load its offered subjects.")

    score_entries = {}

    def load_subjects():
        if class_dropdown.get() not in class_ids:
            messagebox.showwarning(
                "Select class", "Please select one of your assigned classes.",
                parent=root,
            )
            return
        for widget in subject_frame.winfo_children():
            widget.destroy()
        score_entries.clear()
        offered = database.get_school_class_subjects(
            current_workspace["school_id"], class_ids[class_dropdown.get()]
        )
        subjects = offered or ["Mathematics", "English", "Biology"]
        for subject in subjects:
            score_entries[subject] = add_labeled_entry(
                subject_frame, f"{subject} score"
            )

    def save_scores():
        selected_class = class_dropdown.get()
        selected_term = term_dropdown.get()
        registration = registration_entry.get().strip()

        if selected_class not in class_ids:
            messagebox.showerror(
                "Invalid class",
                "Select one of your assigned classes.",
                parent=root
            )
            return

        if not score_entries or selected_term not in term_ids:
            messagebox.showerror(
                "Missing selection",
                "Load the class subjects and select a term.",
                parent=root,
            )
            return

        if not registration:
            messagebox.showerror(
                "Missing information",
                "Enter a registration number.",
                parent=root
            )
            return

        scores = {}
        for subject, entry in score_entries.items():
            try:
                score = float(entry.get())
            except ValueError:
                messagebox.showerror(
                    "Invalid score",
                    f"Enter a number for {subject}.",
                    parent=root
                )
                return

            if not 0 <= score <= 100:
                messagebox.showerror(
                    "Invalid score",
                    f"{subject} must be between 0 and 100.",
                    parent=root
                )
                return

            scores[subject] = score

        try:
            gui_data.save_scores(
                current_workspace, term_ids[selected_term], registration,
                scores, user["id"],
                teacher_id=user["id"], class_id=class_ids[selected_class],
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            messagebox.showerror(
                "Unable to save scores",
                str(error) or "The scores could not be saved.",
                parent=root,
            )
            return

        messagebox.showinfo(
            "Success",
            "Student scores saved successfully.",
            parent=root
        )

        show_teacher_dashboard(user)

    make_button(subject_frame, "Load subjects", load_subjects).pack(anchor="w", pady=(10, 0))

    actions = tk.Frame(panel, bg=WHITE)
    actions.pack(fill="x", pady=(20, 0))

    make_button(
        actions,
        "Save scores",
        save_scores
    ).pack(side="left")

    make_button(
        actions,
        "Cancel",
        lambda: show_teacher_dashboard(user),
        primary=False
    ).pack(side="left", padx=10)


def show_teacher_results_page(user):
    clear_page()

    page_heading(
        "Compile Results",
        "View academic results for students in your assigned classes."
    )

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Your school has not set a current academic year yet.",
            parent=root,
        )
        show_teacher_dashboard(user)
        return

    assigned_ids, assigned_classes = gui_data.teacher_class_ids(
        current_workspace, user["id"]
    )
    class_ids = dict(zip(assigned_classes, assigned_ids))
    terms = current_workspace.get("terms") or []
    term_options = [term["name"] for term in terms]
    term_ids = {term["name"]: term["id"] for term in terms}

    tk.Button(
        page_area,
        text="← Back to Dashboard",
        command=lambda: show_teacher_dashboard(user),
        bg=WHITE,
        fg=NAVY,
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        cursor="hand2"
    ).pack(anchor="w", padx=30, pady=10)

    if not assigned_classes:
        messagebox.showinfo(
            "No assigned classes",
            "You have not been assigned to any class yet.",
            parent=root
        )
        return

    panel = tk.Frame(
        page_area, bg=WHITE, padx=18, pady=18,
        highlightbackground=BORDER, highlightthickness=1
    )
    panel.pack(fill="both", expand=True, padx=30, pady=5)

    selector_row = tk.Frame(panel, bg=WHITE)
    selector_row.pack(fill="x", pady=(0, 12))
    tk.Label(
        selector_row, text="Class: ", bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(side="left")
    class_dropdown = ttk.Combobox(
        selector_row, values=assigned_classes, state="readonly",
        font=("Segoe UI", 10),
    )
    class_dropdown.pack(side="left", padx=(4, 12))
    class_dropdown.set(assigned_classes[0] if assigned_classes else "Select class")
    tk.Label(
        selector_row, text="Term: ", bg=WHITE, fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(side="left")
    term_dropdown = ttk.Combobox(
        selector_row, values=term_options, state="readonly", font=("Segoe UI", 10)
    )
    term_dropdown.pack(side="left", padx=(4, 0))
    term_dropdown.set(term_options[-1] if term_options else "Select term")

    table = ttk.Treeview(panel, show="headings")
    y_scroll = ttk.Scrollbar(panel, orient="vertical", command=table.yview)
    x_scroll = ttk.Scrollbar(panel, orient="horizontal", command=table.xview)
    table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
    table.pack(side="top", fill="both", expand=True)
    y_scroll.pack(side="right", fill="y")
    x_scroll.pack(side="bottom", fill="x")

    def load_results():
        selected_class = class_dropdown.get()
        selected_term = term_dropdown.get()

        if selected_class not in class_ids:
            messagebox.showerror(
                "Invalid class",
                "Select one of your assigned classes.",
                parent=root
            )
            return

        if selected_term not in term_ids:
            messagebox.showerror(
                "Invalid term", "Select a term.", parent=root
            )
            return

        results = gui_data.results_view(
            current_workspace, term_ids[selected_term],
            teacher_id=user["id"], class_id=class_ids[selected_class],
        )
        subjects = []
        for row in results:
            for subject in row.get("subjects", {}):
                if subject not in subjects:
                    subjects.append(subject)
        subjects.sort(key=str.casefold)

        table.configure(
            columns=("name", "registration") + tuple(subjects)
            + ("total", "average", "grade")
        )
        table.heading("name", text="STUDENT")
        table.column("name", width=160, anchor="w")
        table.heading("registration", text="REGISTRATION NO.")
        table.column("registration", width=140)
        for subject in subjects:
            table.heading(subject, text=subject)
            table.column(subject, width=100, anchor="center")
        table.heading("total", text="TOTAL")
        table.column("total", width=90, anchor="center")
        table.heading("average", text="AVERAGE")
        table.column("average", width=90, anchor="center")
        table.heading("grade", text="GRADE")
        table.column("grade", width=70, anchor="center")

        for item in table.get_children():
            table.delete(item)
        for row in results:
            subjects_map = row.get("subjects", {})
            values = (
                row.get("name", ""),
                row.get("reg_no", ""),
                *(subjects_map.get(subject, "-") for subject in subjects),
                row.get("total", "-"),
                f"{row['average']:.2f}%" if row.get("average") is not None else "Pending",
                row.get("grade") or "-",
            )
            table.insert("", "end", values=values)

    make_button(
        panel,
        "Load Results",
        load_results
    ).pack(anchor="w", pady=(15, 0))
    load_results()

def show_teacher_assigned_classes(user):
    clear_page()

    page_heading(
        "My Assigned Classes",
        "View the classes assigned to your teacher account."
    )

    tk.Button(
        page_area,
        text="← Back to Dashboard",
        command=lambda: show_teacher_dashboard(user),
        bg=WHITE,
        fg=NAVY,
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        cursor="hand2"
    ).pack(anchor="w", padx=30, pady=10)

    _, assigned_classes = (
        gui_data.teacher_class_ids(current_workspace, user["id"])
        if current_workspace else ([], [])
    )

    panel = tk.Frame(
        page_area,
        bg=WHITE,
        padx=25,
        pady=20,
        highlightbackground=BORDER,
        highlightthickness=1
    )
    panel.pack(fill="x", padx=30, pady=10)

    section_title(
        panel,
        "Assigned Classes",
        "These are the classes you are authorized to teach."
    )

    if assigned_classes:
        for class_name in assigned_classes:
            tk.Label(
                panel,
                text=f"• {class_name}",
                bg=WHITE,
                fg=NAVY,
                font=("Segoe UI", 11),
                padx=10,
                pady=10
            ).pack(anchor="w")
    else:
        tk.Label(
            panel,
            text="No classes have been assigned to you yet.",
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 10),
            padx=10,
            pady=12
        ).pack(anchor="w")

def show_teacher_dashboard(user):
    clear_page()

    page_heading(
        "Teacher Dashboard",
        f"Welcome, {user['username']}! Manage your academic activities."
    )

    tk.Label(
        page_area,
        text="TEACHER PORTAL",
        bg=BG,
        fg=GREEN,
        font=("Segoe UI", 11, "bold")
    ).pack(anchor="w", padx=30, pady=15)

    make_card(
        page_area,
        "Teacher ID",
        user["username"],
        GREEN,
        "Your registered account"
    )

    _, assigned_classes = (
        gui_data.teacher_class_ids(current_workspace, user["id"])
        if current_workspace else ([], [])
    )

    tk.Label(
        page_area,
        text="My Assigned Classes",
        bg=BG,
        fg=DARK,
        font=("Segoe UI", 15, "bold")
    ).pack(anchor="w", padx=30, pady=(25, 10))

    if assigned_classes:
        for class_name in assigned_classes:
            tk.Label(
                page_area,
                text=f"• {class_name}",
                bg=WHITE,
                fg=NAVY,
                font=("Segoe UI", 11),
                padx=15,
                pady=10
            ).pack(anchor="w", padx=30, pady=3)
    else:
        tk.Label(
            page_area,
            text="No classes have been assigned to you yet.",
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 10),
            padx=15,
            pady=12
        ).pack(anchor="w", padx=30, pady=3)

    tk.Label(
        page_area,
        text="Teaching Activities",
        bg=BG,
        fg=DARK,
        font=("Segoe UI", 15, "bold")
    ).pack(anchor="w", padx=30, pady=(25, 10))

    actions = [
        "Take Attendance",
        "View Assigned Classes",
        "Monitor Student Attendance",
        "Enter Student Scores",
        "Compile Results"
    ]

    for action in actions:
        tk.Button(
            page_area,
                text=action,
    command=lambda name=action: (
        show_attendance_page(user)
        if name == "Take Attendance"
        else show_teacher_assigned_classes(user)
        if name == "View Assigned Classes"
        else show_attendance_history(user)
        if name == "Monitor Student Attendance"
        else show_teacher_scores_page(user)
        if name == "Enter Student Scores"
        else show_teacher_results_page(user)
        if name == "Compile Results"
        else messagebox.showinfo(
            name,
            f"{name} will be connected in the next development stage."
        )
    ),
            bg=WHITE,
            fg=NAVY,
            relief="solid",
            bd=1,
            font=("Segoe UI", 10, "bold"),
            padx=20,
            pady=12,
            cursor="hand2"
        ).pack(anchor="w", padx=30, pady=6)



def show_attendance_page(user):
    from datetime import date

    clear_page()

    page_heading(
        "Take Attendance",
        "Select a class and record student attendance."
    )

    tk.Button(
    page_area,
    text="← Back to Dashboard",
    command=lambda: show_teacher_dashboard(user),
    bg=WHITE,
    fg=NAVY,
    relief="flat",
    font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", padx=30, pady=5)

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Your school has not set a current academic year yet.",
            parent=root,
        )
        show_teacher_dashboard(user)
        return

    assigned_ids, assigned_classes = gui_data.teacher_class_ids(
        current_workspace, user["id"]
    )
    class_ids = dict(zip(assigned_classes, assigned_ids))

    if not assigned_classes:
        messagebox.showinfo(
            "No assigned classes",
            "You have not been assigned to any class yet.",
            parent=root,
        )
        show_teacher_dashboard(user)
        return

    panel = tk.Frame(page_area, bg=WHITE, padx=25, pady=25)
    panel.pack(fill="both", expand=True, padx=30, pady=20)

    tk.Label(
        panel,
        text="Select Class",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=5)

    class_dropdown = ttk.Combobox(
        panel,
        values=assigned_classes,
        state="readonly"
    )

    class_dropdown.pack(fill="x", pady=10)
    if assigned_classes:
            class_dropdown.set("Select class")
    else:
        class_dropdown.set("No classes assigned")
    attendance_frame = tk.Frame(panel, bg=WHITE)
    attendance_frame.pack(fill="both", expand=True)

    def load_class_students():
        for widget in attendance_frame.winfo_children():
            widget.destroy()

        selected_class = class_dropdown.get()

        if selected_class == "Select class":
            messagebox.showwarning(
                "Select Class",
                "Please select a class first.",
                parent=root
            )
            return

        if selected_class not in class_ids:
            messagebox.showerror(
                "Access Denied",
                "You are not assigned to this class.",
                parent=root
            )
            return

        class_students = gui_data.class_roster(
            current_workspace, class_ids[selected_class], teacher_id=user["id"]
        )

        if not class_students:
            tk.Label(
                attendance_frame,
                text="No students found in this class.",
                bg=WHITE,
                fg=RED
            ).pack(anchor="w", pady=15)
            return

        tk.Label(
            attendance_frame,
            text=f"Attendance Date: {date.today()}",
            bg=WHITE,
            fg=DARK,
            font=("Segoe UI", 11, "bold")
        ).pack(anchor="w", pady=10)

        attendance_entries = []

        for student in class_students:
            row = tk.Frame(attendance_frame, bg=WHITE)
            row.pack(fill="x", pady=5)

            tk.Label(
                row,
                text=f"{student['name']} ({student['reg_no']})",
                bg=WHITE,
                fg=DARK,
                width=30,
                anchor="w"
            ).pack(side="left")

            status = ttk.Combobox(
                row,
                values=["Present", "Absent", "Late"],
                state="readonly",
                width=12
            )
            status.set("Present")
            status.pack(side="right")

            attendance_entries.append((student, status))

        def save_attendance():
            statuses = {
                student["enrollment_id"]: status.get()
                for student, status in attendance_entries
            }
            try:
                gui_data.save_day_attendance(
                    current_workspace, class_ids[selected_class],
                    date.today().isoformat(), statuses, user["id"],
                )
            except (ValueError, sqlite3.IntegrityError) as error:
                messagebox.showerror(
                    "Attendance Error",
                    str(error) or "Attendance could not be saved.",
                    parent=root,
                )
                return
            messagebox.showinfo(
                "Success",
                "Attendance saved successfully.",
                parent=root
            )

        tk.Button(
            attendance_frame,
            text="Save Attendance",
            command=save_attendance,
            bg=GREEN,
            fg=WHITE,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=20,
            pady=10
        ).pack(anchor="w", pady=20)

    tk.Button(
        panel,
        text="Load Students",
        command=load_class_students,
        bg=NAVY,
        fg=WHITE,
        font=("Segoe UI", 10, "bold"),
        relief="flat",
        padx=20,
        pady=10
    ).pack(anchor="w", pady=10)


def show_attendance_history(user):
    from datetime import date

    clear_page()

    page_heading(
        "Attendance History",
        "View previously recorded student attendance."
    )
    tk.Button(
    page_area,
    text="← Back to Dashboard",
    command=lambda: show_teacher_dashboard(user),
    bg=WHITE,
    fg=NAVY,
    relief="flat",
    font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", padx=30, pady=5)

    if current_workspace is None:
        messagebox.showwarning(
            "No workspace",
            "Your school has not set a current academic year yet.",
            parent=root,
        )
        show_teacher_dashboard(user)
        return

    assigned_ids, assigned_classes = gui_data.teacher_class_ids(
        current_workspace, user["id"]
    )
    class_ids = dict(zip(assigned_classes, assigned_ids))

    panel = tk.Frame(page_area, bg=WHITE, padx=25, pady=25)
    panel.pack(fill="both", expand=True, padx=30, pady=20)

    tk.Label(
        panel,
        text="Select Class",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w")

    class_dropdown = ttk.Combobox(
        panel,
        values=assigned_classes,
        state="readonly"
    )
    class_dropdown.pack(fill="x", pady=8)
    if assigned_classes:
        class_dropdown.set("Select class")
    else:
        class_dropdown.set("No classes assigned")

    tk.Label(
        panel,
        text="Attendance Date (YYYY-MM-DD)",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(12, 0))

    date_entry = tk.Entry(panel, font=("Segoe UI", 10))
    date_entry.pack(fill="x", pady=8)
    date_entry.insert(0, date.today().isoformat())

    history_frame = tk.Frame(panel, bg=WHITE)
    history_frame.pack(fill="both", expand=True, pady=15)

    def load_history():
        for widget in history_frame.winfo_children():
            widget.destroy()

        selected_class = class_dropdown.get()
        selected_date = date_entry.get().strip()

        if selected_class in ("Select class", "No classes assigned") or not selected_date:
            messagebox.showwarning(
                "Missing Information",
                "Please select a class and enter a date.",
                parent=root
            )
            return

        if selected_class not in class_ids:
            messagebox.showerror(
                "Access Denied",
                "You are not assigned to this class.",
                parent=root
            )
            return

        try:
            date.fromisoformat(selected_date)
        except ValueError:
            messagebox.showerror(
                "Invalid Date",
                "Enter the date in YYYY-MM-DD format.",
                parent=root
            )
            return

        records = gui_data.attendance_for_class(
            current_workspace, class_ids[selected_class], selected_date
        )

        if not records:
            tk.Label(
                history_frame,
                text="No attendance records found for this class and date.",
                bg=WHITE,
                fg=RED
            ).pack(anchor="w", pady=10)
            return

        headings = tk.Frame(history_frame, bg=NAVY)
        headings.pack(fill="x")

        for heading in ("Student Name", "Registration No.", "Status", "Marked By"):
            tk.Label(
                headings,
                text=heading,
                bg=NAVY,
                fg=WHITE,
                font=("Segoe UI", 9, "bold"),
                width=18,
                anchor="w"
            ).pack(side="left", padx=5, pady=8)

        for record in records:
            row = tk.Frame(history_frame, bg=WHITE)
            row.pack(fill="x", pady=3)

            values = (
                record["name"] or "Unknown Student",
                record["reg_no"],
                record["status"] or "Not marked",
                record["marked_by"] or "—",
            )

            for value in values:
                tk.Label(
                    row,
                    text=value,
                    bg=WHITE,
                    fg=DARK,
                    width=18,
                    anchor="w"
                ).pack(side="left", padx=5, pady=5)

        tk.Label(
            history_frame,
            text=f"Total records: {len(records)}",
            bg=WHITE,
            fg=GREEN,
            font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", pady=12)

    tk.Button(
        panel,
        text="View Attendance",
        command=load_history,
        bg=NAVY,
        fg=WHITE,
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        padx=20,
        pady=10
    ).pack(anchor="w", pady=10)




def logout():
    global current_user, current_workspace

    current_user = None
    current_workspace = None

    sidebar.pack_forget()
    main_area.pack_forget()

    show_login_page()


def handle_login(username_entry, password_entry):
    global current_user

    username = username_entry.get().strip()
    password = password_entry.get()

    if not username or not password:
        messagebox.showwarning(
            "Missing Information",
            "Please enter your username and password."
        )
        return

    user = authentication.login_user(username, password)

    if user is None:
        messagebox.showerror(
            "Login Failed",
            "Incorrect username or password."
        )
        return

    current_user = user

    # Remove the login screen
    login_frame.destroy()

    # Display the main application
    main_area.pack(side="right", fill="both", expand=True)
    update_topbar_user(user)

    if user["role"] == "admin":
        sidebar.pack(side="left", fill="y")
        if resolve_workspace(user) is None:
            messagebox.showwarning(
                "Workspace not ready",
                "Set up your school and a current academic year first using the "
                "web application, then log in to the desktop client again.",
                parent=root
            )
            logout()
            return
        show_dashboard()

    elif user["role"] == "teacher":
        sidebar.pack_forget()
        if resolve_workspace(user) is None:
            messagebox.showwarning(
                "Workspace not ready",
                "Your school has not set a current academic year yet, or you "
                "have not been assigned to a school. Ask an administrator to "
                "finish the setup in the web application.",
                parent=root
            )
            logout()
            return
        show_teacher_dashboard(user)

    elif user["role"] == "student":
        sidebar.pack_forget()

        if user["must_change_password"]:
            show_change_password_page(user)
        else:
            show_student_dashboard(user)


def show_login_page():
    global login_frame

    sidebar.pack_forget()
    main_area.pack_forget()

    login_frame = tk.Frame(root, bg=BG)
    login_frame.pack(fill="both", expand=True)

    login_card = tk.Frame(
    login_frame,
    bg=WHITE,
    padx=50,
    pady=38,
    highlightbackground="#DCE3ED",
    highlightthickness=1
    )
    login_card.place(relx=0.5, rely=0.5, anchor="center")

    logo_image = Image.open(LOGO_PATH).convert("RGBA")
    logo_image.thumbnail((280, 150), Image.Resampling.LANCZOS)

    login_frame.logo_image = ImageTk.PhotoImage(logo_image)

    tk.Label(
        login_card,
        image=login_frame.logo_image,
        bg=WHITE
    ).pack(pady=(0, 10))

    tk.Label(
        login_card,
        text="SCHOOL MANAGEMENT SYSTEM",
        bg=WHITE,
        fg=BLUE,
        font=("Segoe UI", 9, "bold")
    ).pack(pady=(0, 25))

    tk.Label(
        login_card,
        text="Welcome Back",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 17, "bold")
    ).pack(anchor="w")

    tk.Label(
        login_card,
        text="Sign in to access your school dashboard.",
        bg=WHITE,
        fg=MUTED,
        font=("Segoe UI", 9)
    ).pack(anchor="w", pady=(5, 20))

    tk.Label(
        login_card,
        text="Username / ID",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 9, "bold")
    ).pack(anchor="w")

    username_entry = tk.Entry(
        login_card,
        width=38,
        font=("Segoe UI", 11),
        relief="solid",
        bd=1
    )
    username_entry.pack(pady=(7, 16), ipady=9)

    tk.Label(
        login_card,
        text="Password",
        bg=WHITE,
        fg=DARK,
        font=("Segoe UI", 9, "bold")
    ).pack(anchor="w")

    password_entry = tk.Entry(
        login_card,
        width=38,
        show="*",
        font=("Segoe UI", 11),
        relief="solid",
        bd=1
    )
    password_entry.pack(pady=(7, 20), ipady=9)

    tk.Button(
        login_card,
        text="Sign In",
        command=lambda: handle_login(
            username_entry,
            password_entry
        ),
        bg=BLUE,
        fg=WHITE,
        activebackground=NAVY,
        activeforeground=WHITE,
        relief="flat",
        font=("Segoe UI", 11, "bold"),
        padx=20,
        pady=12,
        cursor="hand2"
    ).pack(fill="x")

    tk.Label(
        login_card,
        text="A ZAIEON TECHNOLOGIES PRODUCT",
        bg=WHITE,
        fg=MUTED,
        font=("Segoe UI", 8, "bold")
    ).pack(pady=(24, 0))

    username_entry.focus_set()

    # Press Enter to log in
    password_entry.bind(
        "<Return>",
        lambda event: handle_login(
            username_entry,
            password_entry
        )
    )


# -------------------- START APPLICATION --------------------

show_login_page()
root.mainloop()
