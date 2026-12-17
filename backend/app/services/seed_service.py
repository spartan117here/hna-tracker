from datetime import date
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password, verify_password
from app.models.auth import Permission, Role, RolePermission, User, UserRole
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event, EventSourceTarget
from app.models.followups import Followup, FollowupType
from app.models.organization import Branch, Employee, EmployeeBranchHistory
from app.models.sales import (
    Incentive,
    IncentivePolicy,
    Purchase,
    PurchaseAttribution,
    PurchaseItem,
)
from app.models.system import SystemSetting
from app.services.employee_matching_service import normalize_employee_name


ROLES_SEED = [
    ("super_admin", "Super Admin", "Full system access, user management, configuration, all branches and events"),
    ("admin", "Admin", "Customer management, Excel imports, employee management, reports, event management"),
    ("agm_ags", "AGM / AGS", "View all participating branches, overall performance, management dashboards, authorized reports"),
    ("branch_manager", "Branch Manager", "Access assigned branch employees, branch customers, performance, and branch reports"),
    ("salesperson", "Salesperson", "Access permitted customer and invitation records and own performance/follow-ups"),
]

PERMISSIONS_SEED = [
    ("dashboard.view", "View Dashboards", "dashboard"),
    ("events.read", "View Events", "events"),
    ("events.write", "Manage Events", "events"),
    ("branches.read", "View Branches", "branches"),
    ("branches.write", "Manage Branches", "branches"),
    ("employees.read", "View Employees", "employees"),
    ("employees.write", "Manage Employees", "employees"),
    ("customers.read", "View Customers", "customers"),
    ("customers.write", "Manage Customers", "customers"),
    ("invitations.read", "View Invitations", "invitations"),
    ("invitations.write", "Manage Invitations", "invitations"),
    ("attendance.read", "View Attendance", "attendance"),
    ("attendance.write", "Record Attendance", "attendance"),
    ("followups.read", "View Follow-ups", "followups"),
    ("followups.write", "Record Follow-ups", "followups"),
    ("imports.read", "View Excel Imports", "imports"),
    ("imports.write", "Upload & Confirm Excel Imports", "imports"),
    ("purchases.read", "View Purchases & Attributions", "purchases"),
    ("purchases.write", "Stage & Reconcile Purchases", "purchases"),
    ("incentives.read", "View Incentives", "incentives"),
    ("incentives.write", "Manage Incentive Policies & Approvals", "incentives"),
    ("reports.read", "View Reports", "reports"),
    ("reports.export", "Export Reports (CSV/Excel)", "reports"),
    ("users.read", "View Users & Roles", "users"),
    ("users.write", "Manage Users & Roles", "users"),
    ("settings.read", "View System Settings", "settings"),
    ("settings.write", "Manage System Settings", "settings"),
]

ROLE_PERMISSION_MAP = {
    "super_admin": [p[0] for p in PERMISSIONS_SEED],
    "admin": [
        "dashboard.view", "events.read", "events.write", "branches.read", "branches.write",
        "employees.read", "employees.write", "customers.read", "customers.write",
        "invitations.read", "invitations.write", "attendance.read", "attendance.write",
        "followups.read", "followups.write", "imports.read", "imports.write",
        "purchases.read", "purchases.write", "incentives.read", "reports.read", "reports.export",
        "settings.read",
    ],
    "agm_ags": [
        "dashboard.view", "events.read", "branches.read", "employees.read", "customers.read",
        "invitations.read", "attendance.read", "followups.read", "imports.read",
        "purchases.read", "incentives.read", "reports.read", "reports.export", "settings.read",
    ],
    "branch_manager": [
        "dashboard.view", "events.read", "branches.read", "employees.read", "customers.read",
        "invitations.read", "attendance.read", "attendance.write", "followups.read", "followups.write",
        "purchases.read", "incentives.read", "reports.read", "reports.export",
    ],
    "salesperson": [
        "dashboard.view", "events.read", "customers.read", "invitations.read",
        "attendance.read", "followups.read", "followups.write", "purchases.read", "incentives.read",
    ],
}

BRANCHES_SEED = [
    # Official branches matching Pothys Swarna Mahal HNI Invite Tracker
    ("CHR", "Chromepet", "Chromepet, GST Road", "Chennai", True),
    ("PAD", "Padi", "Padi, MTH Road", "Chennai", True),
    ("PNM", "PNM", "Poonamallee High Road", "Chennai", True),
    ("KPM", "KPM", "Kancheepuram", "Kancheepuram", False),
    ("PDY", "Pondy", "Puducherry", "Puducherry", False),
    ("TPJ", "TPJ", "Tiruchirappalli", "Tiruchirappalli", False),
    ("SLM", "SLM", "Salem", "Salem", False),
    ("CBE", "CBE", "Coimbatore", "Coimbatore", False),
    ("TVL", "TVL", "Tirunelveli", "Tirunelveli", False),
    ("NGL", "NGL", "Nagercoil", "Nagercoil", False),
    ("TVM", "TVM", "Thiruvananthapuram", "Thiruvananthapuram", False),
    ("VLY", "VLY", "Valliyoor", "Valliyoor", False),
]

SOURCE_TARGETS_SEED = [
    ("Chromepet", "CHR", 300, 1),
    ("Padi", "PAD", 300, 2),
    ("PNM", "PNM", 100, 3),
    ("KPM", "KPM", 50, 4),
    ("Pondy", "PDY", 30, 5),
    ("TPJ", "TPJ", 10, 6),
    ("SLM", "SLM", 10, 7),
    ("CBE", "CBE", 10, 8),
    ("TVL", "TVL", 10, 9),
    ("NGL", "NGL", 10, 10),
    ("TVM", "TVM", 10, 11),
    ("VLY", "VLY", 10, 12),
    ("Other marketing", None, 150, 13),
]

FOLLOWUP_TYPES_SEED = [
    ("telecall", "Telecall", "Outbound telephone follow-up with invited HNI customer", True, False, 1),
    ("rls", "RLS", "Relationship / Retail Loyalty Service follow-up", True, False, 2),
    ("pending_type_3", "Follow-up Type 3 (Pending Confirmation)", "Reserved slot pending management confirmation", False, True, 3),
    ("pending_type_4", "Follow-up Type 4 (Pending Confirmation)", "Reserved slot pending management confirmation", False, True, 4),
]

SETTINGS_SEED = [
    (
        "event_year_config",
        {"event_year": None, "provisional_start_date": "2027-02-06", "provisional_end_date": "2027-02-07", "confirmed": False},
        "Event year is pending final management confirmation. Provisional dates Feb 6–7 are configurable.",
        True,
    ),
    (
        "participating_branches_config",
        {"required_count": 5, "confirmed": False, "note": "Verify the exact five participating Chennai branches in Branches & Settings."},
        "Exact identities of the five participating Chennai branches are configurable and pending confirmation.",
        True,
    ),
    (
        "erp_sales_integration",
        {"mode": "staging_manual_or_csv", "erp_connected": False, "product_fields_confirmed": False},
        "Actual ERP sales access and product-level reporting fields require IT/ERP investigation.",
        True,
    ),
    (
        "incentive_policy_config",
        {"formula_approved": False, "calculation_enabled": False, "note": "Calculations remain locked until management approves the official formula."},
        "Incentive percentage and formula remain disabled until management approval.",
        True,
    ),
    (
        "followup_excel_structure",
        {"confirmed_types": ["Telecall", "RLS"], "pending_types_count": 2, "excel_inspected": False},
        "Two remaining follow-up types and exact follow-up workbook layout are pending inspection.",
        True,
    ),
    (
        "employee_master_status",
        {"master_workbook_imported": False, "note": "Demo employees seeded; import official employee master when available."},
        "Official employee master workbook pending upload.",
        True,
    ),
]


def seed_initial_data(db: Session) -> None:
    """Idempotently seed baseline RBAC, branches, event template, settings, and synthetic demo data."""
    settings = get_settings()

    # 1. Permissions & Roles
    perm_by_code = {p.code: p for p in db.execute(select(Permission)).scalars().all()}
    for code, name, module in PERMISSIONS_SEED:
        if code not in perm_by_code:
            p = Permission(code=code, name=name, module=module)
            db.add(p)
            db.flush()
            perm_by_code[code] = p

    role_by_code = {r.code: r for r in db.execute(select(Role)).scalars().all()}
    for code, name, desc in ROLES_SEED:
        if code not in role_by_code:
            r = Role(code=code, name=name, description=desc)
            db.add(r)
            db.flush()
            role_by_code[code] = r

    for role_code, perm_codes in ROLE_PERMISSION_MAP.items():
        role = role_by_code[role_code]
        existing_perm_ids = {
            rp.permission_id
            for rp in db.execute(select(RolePermission).where(RolePermission.role_id == role.id)).scalars().all()
        }
        for pc in perm_codes:
            p = perm_by_code[pc]
            if p.id not in existing_perm_ids:
                db.add(RolePermission(role_id=role.id, permission_id=p.id))
    db.flush()

    # 2. Branches & safe cleanup of any legacy placeholder branches
    all_branches = list(db.execute(select(Branch)).scalars().all())
    branch_by_code = {b.branch_code: b for b in all_branches}
    for bcode, bname, loc, city, participating in BRANCHES_SEED:
        if bcode not in branch_by_code:
            b = Branch(
                branch_code=bcode,
                branch_name=bname,
                location=loc,
                city=city,
                is_participating=participating,
                is_active=True,
            )
            db.add(b)
            db.flush()
            branch_by_code[bcode] = b

    placeholder_branches = [
        b
        for b in all_branches
        if b.branch_code in {"CHN4", "CHN5"}
        or "tbd" in (b.branch_name or "").lower()
        or "chennai branch" in (b.branch_name or "").lower()
    ]
    if placeholder_branches:
        chr_branch = branch_by_code.get("CHR")
        if chr_branch:
            chr_branch.is_participating = True
        placeholder_ids = [b.id for b in placeholder_branches]

        for u in db.execute(select(User).where(User.branch_id.in_(placeholder_ids))).scalars().all():
            u.branch_id = None
        for emp in db.execute(select(Employee).where(Employee.current_branch_id.in_(placeholder_ids))).scalars().all():
            emp.current_branch_id = None
        for hist in db.execute(
            select(EmployeeBranchHistory).where(EmployeeBranchHistory.branch_id.in_(placeholder_ids))
        ).scalars().all():
            db.delete(hist)
        for tgt in db.execute(
            select(EventSourceTarget).where(EventSourceTarget.branch_id.in_(placeholder_ids))
        ).scalars().all():
            tgt.branch_id = None
        for inv in db.execute(
            select(Invitation).where(Invitation.inviting_branch_id.in_(placeholder_ids))
        ).scalars().all():
            inv.inviting_branch_id = None
        if chr_branch:
            for pur in db.execute(select(Purchase).where(Purchase.purchasing_branch_id.in_(placeholder_ids))).scalars().all():
                pur.purchasing_branch_id = chr_branch.id
            for attr in db.execute(
                select(PurchaseAttribution).where(
                    (PurchaseAttribution.original_inviting_branch_id.in_(placeholder_ids))
                    | (PurchaseAttribution.purchasing_branch_id.in_(placeholder_ids))
                )
            ).scalars().all():
                if attr.original_inviting_branch_id in placeholder_ids:
                    attr.original_inviting_branch_id = chr_branch.id
                if attr.purchasing_branch_id in placeholder_ids:
                    attr.purchasing_branch_id = chr_branch.id
            for inc in db.execute(select(Incentive).where(Incentive.branch_id.in_(placeholder_ids))).scalars().all():
                inc.branch_id = chr_branch.id

        db.flush()
        for pb in placeholder_branches:
            db.delete(pb)
        db.flush()

    # 3. Follow-up types
    existing_ft = {ft.code: ft for ft in db.execute(select(FollowupType)).scalars().all()}
    for code, name, desc, active, placeholder, order in FOLLOWUP_TYPES_SEED:
        if code not in existing_ft:
            db.add(
                FollowupType(
                    code=code,
                    name=name,
                    description=desc,
                    is_active=active,
                    is_system_placeholder=placeholder,
                    display_order=order,
                )
            )
    db.flush()

    # 4. System settings
    existing_settings = {s.setting_key: s for s in db.execute(select(SystemSetting)).scalars().all()}
    for key, val, desc, pending in SETTINGS_SEED:
        if key not in existing_settings:
            db.add(
                SystemSetting(
                    setting_key=key,
                    setting_value=val,
                    description=desc,
                    is_pending_confirmation=pending,
                )
            )
    db.flush()

    # 5. Primary Event (Feb 6 - Feb 7, year pending confirmation)
    event = db.execute(select(Event).where(Event.event_code == "PSM-HNA-FEB")).scalar_one_or_none()
    if not event:
        event = Event(
            event_code="PSM-HNA-FEB",
            event_name="Pothys Swarna Mahal HNA Showcase (Feb 6–7)",
            start_date=date(2027, 2, 6),
            end_date=date(2027, 2, 7),
            event_year=None,
            is_year_confirmed=False,
            status="active",
            description="Master HNI Customer Event scheduled for Feb 6 and Feb 7. Event year is configurable and pending final confirmation.",
        )
        db.add(event)
        db.flush()

    existing_targets = {
        t.source_name: t
        for t in db.execute(select(EventSourceTarget).where(EventSourceTarget.event_id == event.id)).scalars().all()
    }
    for src_name, bcode, target, order in SOURCE_TARGETS_SEED:
        b_id = branch_by_code[bcode].id if bcode and bcode in branch_by_code else None
        if src_name not in existing_targets:
            db.add(
                EventSourceTarget(
                    event_id=event.id,
                    source_name=src_name,
                    branch_id=b_id,
                    invite_target=target,
                    display_order=order,
                )
            )
        elif existing_targets[src_name].branch_id is None and b_id is not None:
            existing_targets[src_name].branch_id = b_id
    db.flush()

    # 6. Pending Incentive Policy
    existing_policy = db.execute(select(IncentivePolicy).where(IncentivePolicy.event_id == event.id)).scalar_one_or_none()
    if not existing_policy:
        db.add(
            IncentivePolicy(
                event_id=event.id,
                policy_name="HNA Event Incentive Policy (Pending Management Approval)",
                status="pending_management_approval",
                is_calculation_enabled=False,
                formula_config={"formula_defined": False, "rates": {}},
                notes="Incentive calculation remains disabled until management approves the official percentage/formula.",
            )
        )
        db.flush()

    # 7. Single Shared Application Login Account (securely initialized without creating extra users)
    shared_username = settings.SHARED_LOGIN_USERNAME.strip()
    shared_password = settings.SHARED_LOGIN_PASSWORD
    super_admin_role = role_by_code["super_admin"]

    # Disable any legacy multi-user accounts while keeping existing records intact
    all_users = list(db.execute(select(User)).scalars().all())
    shared_user = None
    for existing_user in all_users:
        if existing_user.username == shared_username:
            shared_user = existing_user
        else:
            existing_user.is_active = False

    if shared_user is None:
        if not shared_password:
            raise RuntimeError(
                f"SHARED_LOGIN_PASSWORD must be configured to initialize the '{shared_username}' account."
            )
        shared_user = User(
            username=shared_username,
            email="hna-tracker@pothysswarnamahal.com",
            full_name=settings.SHARED_LOGIN_FULL_NAME,
            hashed_password=hash_password(shared_password),
            branch_id=None,
            employee_id=None,
            is_active=True,
        )
        db.add(shared_user)
        db.flush()
    else:
        if shared_user.email.endswith(".local"):
            shared_user.email = "hna-tracker@pothysswarnamahal.com"
        shared_user.full_name = settings.SHARED_LOGIN_FULL_NAME
        shared_user.branch_id = None
        shared_user.employee_id = None
        shared_user.is_active = True
        # Never overwrite an existing production user's password on startup;
        # password changes happen explicitly via Settings -> Change Password.
        if not settings.is_production and shared_password:
            pw_customized = db.execute(
                select(SystemSetting).where(SystemSetting.setting_key == "shared_password_customized")
            ).scalar_one_or_none()
            if not (pw_customized and (pw_customized.setting_value or {}).get("customized")):
                if not verify_password(shared_password, shared_user.hashed_password):
                    shared_user.hashed_password = hash_password(shared_password)

    has_super_role = db.execute(
        select(UserRole).where(
            UserRole.user_id == shared_user.id,
            UserRole.role_id == super_admin_role.id,
        )
    ).scalar_one_or_none()
    if not has_super_role:
        db.add(UserRole(user_id=shared_user.id, role_id=super_admin_role.id))
    db.flush()

    # 8. Synthetic Demo Employees and Sample Business Records (only when explicitly enabled in non-production)
    has_customers = db.execute(select(Customer.id).limit(1)).scalar_one_or_none() is not None
    if not settings.allow_demo_seeding or has_customers:
        db.commit()
        return

    demo_employees_spec = [
        ("EMP001", "Arjun Nair", "CHR", "Senior Jewellery Consultant", "9840010001"),
        ("EMP002", "Priya Sundaram", "CHR", "Relationship Executive", "9840010002"),
        ("EMP003", "Karthik S", "CHR", "Client Advisor", "9840010003"),
        ("EMP004", "Meenakshi R", "PAD", "Senior Jewellery Consultant", "9840010004"),
        ("EMP005", "Karthik S", "PAD", "Relationship Executive", "9840010005"),  # Intentional duplicate name for ambiguity testing!
        ("EMP006", "Vignesh Balaji", "PNM", "Client Advisor", "9840010006"),
        ("EMP007", "Divya Krishnan", "KPM", "Relationship Executive", "9840010007"),
        ("EMP008", "Suresh Babu", "PDY", "Senior Jewellery Consultant", "9840010008"),
    ]
    emp_by_code = {}
    for ecode, ename, bcode, desig, mobile in demo_employees_spec:
        emp = db.execute(select(Employee).where(Employee.employee_code == ecode)).scalar_one_or_none()
        if not emp:
            branch = branch_by_code[bcode]
            emp = Employee(
                employee_code=ecode,
                employee_name=ename,
                normalized_name=normalize_employee_name(ename),
                current_branch_id=branch.id,
                designation=desig,
                mobile_number=mobile,
                is_active=True,
            )
            db.add(emp)
            db.flush()
            db.add(
                EmployeeBranchHistory(
                    employee_id=emp.id,
                    branch_id=branch.id,
                    effective_from=date(2026, 1, 1),
                    effective_to=None,
                    transfer_reason="Initial branch assignment (demo seed)",
                )
            )
        emp_by_code[ecode] = emp

    # Synthetic Demo Customers, Invitations, Attendance & Follow-ups
    telecall_ft = db.execute(select(FollowupType).where(FollowupType.code == "telecall")).scalar_one()
    rls_ft = db.execute(select(FollowupType).where(FollowupType.code == "rls")).scalar_one()

    demo_customers = [
        ("SYN-CUST-1001", "Lakshmi Narayanan (Demo)", "9841001001", "Existing Swarna Mahal customer", "Chromepet", "EMP001", "Confirmed", Decimal("185.500"), Decimal("4.250"), Decimal("320.000"), "Attended", "Morning", "Not applicable", None),
        ("SYN-CUST-1002", "Raghavan Iyer (Demo)", "9841001002", "Pothys textile HNI", "Chromepet", "EMP001", "Confirmed", Decimal("240.000"), Decimal("6.800"), Decimal("150.000"), "Attended", "Afternoon", "Attended", "Evening"),
        ("SYN-CUST-1003", "Anitha Venkatesh (Demo)", "9841001003", "New HNI", "Chromepet", "EMP002", "Interested", Decimal("95.000"), Decimal("1.500"), Decimal("0.000"), "No-show", None, "Not applicable", None),
        ("SYN-CUST-1004", "Subramanian K (Demo)", "9841001004", "Top vendor", "Padi", "EMP004", "Confirmed", Decimal("310.250"), Decimal("8.100"), Decimal("500.000"), "Attended", "Evening", "Not applicable", None),
        ("SYN-CUST-1005", "Padmavathi S (Demo)", "9841001005", "Existing Swarna Mahal customer", "Padi", "EMP004", "Follow-up needed", Decimal("120.000"), Decimal("2.400"), Decimal("210.000"), "Not applicable", None, "Attended", "Morning"),
        ("SYN-CUST-1006", "Gokulakrishnan M (Demo)", "9841001006", "New HNI", "PNM", "EMP006", "Confirmed", Decimal("150.000"), Decimal("3.200"), Decimal("100.000"), "Attended", "Morning", "Not applicable", None),
        ("SYN-CUST-1007", "Revathi Balasubramanian (Demo)", "9841001007", "Pothys textile HNI", "PNM", "EMP006", "No response", Decimal("75.500"), Decimal("0.900"), Decimal("80.000"), "Not applicable", None, "Not applicable", None),
        ("SYN-CUST-1008", "Nandini Rajendran (Demo)", "9841001008", "Other", "Other marketing", "EMP007", "Declined", Decimal("60.000"), Decimal("0.000"), Decimal("250.000"), "Not applicable", None, "Not applicable", None),
    ]

    cust_map = {}
    inv_map = {}
    for ext_id, cname, mobile, cat, src, ecode, status_str, g_wt, d_cts, s_wt, d1_stat, d1_slot, d2_stat, d2_slot in demo_customers:
        c = Customer(
            external_customer_id=ext_id,
            customer_name=cname,
            mobile_number=mobile,
            customer_category=cat,
            gold_weight=g_wt,
            diamond_cts=d_cts,
            silver_weight=s_wt,
            notes="Synthetic demonstration record",
        )
        db.add(c)
        db.flush()
        cust_map[ext_id] = c

        emp = emp_by_code[ecode]
        inv = Invitation(
            event_id=event.id,
            customer_id=c.id,
            source=src,
            inviting_employee_id=emp.id,
            original_inviter_name=emp.employee_name,
            inviting_branch_id=None if src == "Other marketing" else emp.current_branch_id,
            invitation_status=status_str,
            match_status="matched",
            is_personal_invitation=True,
        )
        db.add(inv)
        db.flush()
        inv_map[ext_id] = inv

        db.add(
            EventAttendance(
                invitation_id=inv.id,
                event_date=date(2027, 2, 6),
                attendance_status=d1_stat,
                time_slot=d1_slot,
            )
        )
        db.add(
            EventAttendance(
                invitation_id=inv.id,
                event_date=date(2027, 2, 7),
                attendance_status=d2_stat,
                time_slot=d2_slot,
            )
        )
        db.add(
            Followup(
                invitation_id=inv.id,
                followup_type_id=telecall_ft.id if status_str != "Follow-up needed" else rls_ft.id,
                followup_date=date(2027, 1, 28),
                employee_id=emp.id,
                response_status=status_str,
                remarks="Synthetic demo follow-up entry",
            )
        )

    # Synthetic Cross-Branch Purchase Demonstration (Chromepet customer buys at Padi on Feb 6)
    p1 = Purchase(
        event_id=event.id,
        invoice_number="DEMO-PAD-2027-001",
        invoice_date=date(2027, 2, 6),
        purchasing_branch_id=branch_by_code["PAD"].id,
        customer_id=cust_map["SYN-CUST-1001"].id,
        external_customer_id="SYN-CUST-1001",
        customer_name_raw="Lakshmi Narayanan (Demo)",
        mobile_number_raw="9841001001",
        total_amount=Decimal("645000.00"),
        net_amount=Decimal("645000.00"),
        gold_weight=Decimal("78.500"),
        diamond_cts=Decimal("1.800"),
        silver_weight=Decimal("0.000"),
        is_event_date_eligible=True,
        reconciliation_status="matched",
    )
    db.add(p1)
    db.flush()
    db.add(
        PurchaseItem(
            purchase_id=p1.id,
            item_description="22K Bridal Gold Necklace Set (Demo)",
            category="Gold Jewellery",
            quantity=Decimal("1.000"),
            gross_weight=Decimal("80.000"),
            net_weight=Decimal("78.500"),
            diamond_cts=Decimal("1.800"),
            item_amount=Decimal("645000.00"),
        )
    )
    inv1 = inv_map["SYN-CUST-1001"]
    attr1 = PurchaseAttribution(
        purchase_id=p1.id,
        invitation_id=inv1.id,
        original_inviting_employee_id=inv1.inviting_employee_id,
        original_inviting_branch_id=inv1.inviting_branch_id,
        purchasing_branch_id=branch_by_code["PAD"].id,
        is_cross_branch=True,
        attribution_status="eligible_pending_policy",
        attribution_notes="Cross-branch purchase: invited by Chromepet, billed at Padi on eligible event date.",
    )
    db.add(attr1)
    db.flush()
    db.add(
        Incentive(
            event_id=event.id,
            policy_id=None,
            purchase_attribution_id=attr1.id,
            employee_id=inv1.inviting_employee_id,
            branch_id=inv1.inviting_branch_id,
            eligible_amount=Decimal("645000.00"),
            calculated_incentive_amount=None,
            status="policy_pending",
        )
    )

    db.commit()
