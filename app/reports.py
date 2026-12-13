import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ORANGE = colors.HexColor("#f36b3f")
INK = colors.HexColor("#202633")


def pdf_document(title, blocks, wide=False):
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4) if wide else A4,
        rightMargin=18 * mm, leftMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title=title, author="WorkForce HRMS")
    def footer(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#6b7280"))
        canvas.drawString(18 * mm, 10 * mm, "WorkForce HRMS | Confidential")
        canvas.drawRightString(document.pagesize[0] - 18 * mm, 10 * mm, str(document.page))
    doc.build(blocks, onFirstPage=footer, onLaterPages=footer)
    output.seek(0)
    return output


def payslip_pdf(payroll):
    styles = getSampleStyleSheet()
    styles["Title"].textColor = INK
    employee, figures = payroll.employee, payroll.figures
    identity = figures.get("employee_snapshot", {"name": employee.name, "number": employee.number,
        "position": employee.position, "department": employee.department})
    blocks = [Paragraph("WorkForce", styles["Title"]), Paragraph("EMPLOYEE PAYSLIP", styles["Heading2"]), Spacer(1, 5 * mm),
        Paragraph(escape(employee.name), styles["Heading2"]),
        Paragraph(escape(f"{identity['number']} | {identity['position']} | {identity['department']}"), styles["Normal"]),
        Spacer(1, 3 * mm), Paragraph(f"Period: {payroll.starts_on} to {payroll.ends_on} | {payroll.frequency} | {payroll.status}", styles["Normal"]), Spacer(1, 8 * mm)]
    entries = [("EARNINGS", "PHP"), ("Basic pay", figures["base_pay"]), ("Other taxable earnings", figures["earnings"]),
        ("Eligible non-taxable earnings", figures["non_taxable"]), ("Approved ordinary overtime", figures["overtime"]),
        ("GROSS PAY", figures["gross"]), ("DEDUCTIONS", "PHP"), ("SSS employee share", figures["sss"]),
        ("PhilHealth employee share", figures["philhealth"]), ("Pag-IBIG employee share", figures["pagibig"]),
        ("BIR withholding tax", figures["tax"]), ("Attendance adjustments", figures["attendance_deduction"]),
        ("Other deductions", figures["other_deductions"]), ("TOTAL DEDUCTIONS", figures["total_deductions"]), ("NET TAKE-HOME PAY", figures["net"])]
    table = Table([[label, f"{value:,.2f}" if isinstance(value, (int, float)) else value] for label, value in entries], colWidths=[120 * mm, 50 * mm])
    table.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK), ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fff0e9")), ("BACKGROUND", (0, 6), (-1, 6), colors.HexColor("#f3f4f6")),
        ("BACKGROUND", (0, -1), (-1, -1), ORANGE), ("TEXTCOLOR", (0, -1), (-1, -1), colors.white),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("LINEBELOW", (0, 5), (-1, 5), 0.5, colors.HexColor("#e5e7eb"))]))
    blocks += [table, Spacer(1, 6 * mm), Paragraph(escape("Rate table: " + figures["rate_version"]), styles["Normal"]),
        Paragraph("Taxable compensation: PHP " + f"{figures['taxable']:,.2f}", styles["Normal"])]
    if figures.get("configuration"):
        configuration = figures["configuration"]
        policy = configuration["policy"]
        blocks.append(Paragraph(escape(f"Policy basis: {policy['workdays_per_month']} days / {policy['hours_per_day']} hours. Configuration effective: {configuration['effective_from'] or 'preserved baseline'}."), styles["Normal"]))
        blocks.append(Paragraph(escape(f"Included in attendance adjustments: absence PHP {figures.get('absence_deduction', 0):,.2f}; unpaid leave PHP {figures.get('unpaid_leave_deduction', 0):,.2f}."), styles["Normal"]))
        if "lateness_deduction" in figures:
            blocks.append(Paragraph(escape(f"Authorized attendance adjustments: lateness PHP {figures.get('lateness_deduction', 0):,.2f}; undertime PHP {figures.get('undertime_deduction', 0):,.2f}. Late detection alone does not authorize a deduction."), styles["Normal"]))
        if "deductible_late_seconds" in figures:
            seconds = figures["deductible_late_seconds"]
            blocks.append(Paragraph(escape(f"Deductible lateness: {seconds//60} min {seconds%60} sec. Grace treatment: {policy.get('late_deduction_mode', 'scheduled_start')}. HR policy basis: {policy.get('attendance_deduction_basis') or 'None recorded'}."), styles["Normal"]))
    basis = figures.get("pay_basis")
    if basis:
        blocks.append(Paragraph(escape(f"Salary basis: {basis['paid_calendar_days']} paid calendar day(s), {basis['paid_start']} to {basis['paid_end']}. {basis['method']}."), styles["Normal"]))
    return pdf_document("WorkForce Payslip", blocks)


def report_pdf(kind, headers, rows, scope=None):
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle("Cell", parent=styles["Normal"], fontSize=8, leading=11)
    data = [[Paragraph(escape(str(cell)), cell_style) for cell in headers]]
    data += [[Paragraph(escape(str(cell)), cell_style) for cell in row] for row in rows]
    if not rows:
        data += [[Paragraph("No records in this period.", cell_style)] + [""] * (len(headers) - 1)]
    table = Table(data, repeatRows=1, colWidths=[261 * mm / len(headers)] * len(headers), hAlign="LEFT")
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fff0e9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafa")]),
        ("LINEBELOW", (0, 0), (-1, 0), 0.7, ORANGE)]))
    blocks = [Paragraph("WorkForce " + kind.title() + " Report", styles["Title"]),
              Paragraph(f"{len(rows)} record(s)", styles["Normal"])]
    if scope:
        blocks.append(Paragraph(escape(scope), styles["Normal"]))
    return pdf_document("WorkForce " + kind.title() + " Report", blocks + [Spacer(1, 6 * mm), table], wide=True)
