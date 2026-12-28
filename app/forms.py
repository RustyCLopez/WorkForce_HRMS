"""Lesson 8: reusable Flask-WTF forms and server-side validators."""
from flask_wtf import FlaskForm
from wtforms import DateField, DecimalField, PasswordField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.fields import SelectChoice
from wtforms.validators import DataRequired, Email, Length, NumberRange, Optional, Regexp


def trimmed(value):
    return value.strip() if isinstance(value, str) else value


class LoginForm(FlaskForm):
    email = StringField("Email address", filters=[trimmed], validators=[DataRequired(), Email(), Length(max=160)])
    password = PasswordField("Password", validators=[DataRequired(), Length(max=200)])
    submit = SubmitField("Sign in")


class EmployeeForm(FlaskForm):
    number = StringField("Employee number", filters=[trimmed], validators=[DataRequired(), Length(max=30), Regexp(r"^[A-Za-z0-9_-]+$")])
    name = StringField("Full name", filters=[trimmed], validators=[DataRequired(), Length(min=2, max=120)])
    first_name = StringField("First name", filters=[trimmed], validators=[Optional(), Length(max=80)])
    middle_initial = StringField("Middle initial (optional)", filters=[trimmed], validators=[Optional(), Length(max=8)])
    last_name = StringField("Last name", filters=[trimmed], validators=[Optional(), Length(max=80)])
    name_extension = SelectField("Extension (optional)", choices=[SelectChoice("", "None"), *[SelectChoice(value) for value in ("Jr.", "Sr.", "II", "III", "IV", "V")]], validators=[Optional()])
    contact_number = StringField("Contact number", filters=[trimmed], validators=[Optional(), Length(max=30), Regexp(r"^\+?(?=(?:[^0-9]*[0-9]){7,15}[^0-9]*$)[0-9 ()-]{7,30}$", message="Enter a contact number with 7 to 15 digits.")])
    email = StringField("Email address", filters=[trimmed], validators=[DataRequired(), Email(), Length(max=160)])
    department = StringField("Department", filters=[trimmed], validators=[DataRequired(), Length(max=80)])
    position = StringField("Job title", filters=[trimmed], validators=[DataRequired(), Length(max=100)])
    hired_on = DateField("Hire date", validators=[DataRequired()])
    salary = DecimalField("Monthly salary", validators=[DataRequired(), NumberRange(min=1, max=10000000)])
    employment_type = SelectField("Employment type", choices=["Full-time", "Part-time", "Contract", "Probationary"])
    status = SelectField("Status", choices=["Active", "Inactive"])
    password = PasswordField("Initial portal password", validators=[Optional(), Length(min=12, max=200)])


class LeaveForm(FlaskForm):
    kind = SelectField("Leave type", choices=["Vacation", "Sick", "Emergency", "Unpaid"], validators=[DataRequired()])
    starts_on = DateField("Start date", validators=[DataRequired()])
    ends_on = DateField("End date", validators=[DataRequired()])
    reason = TextAreaField("Reason", filters=[trimmed], validators=[DataRequired(), Length(min=5, max=1000)])
