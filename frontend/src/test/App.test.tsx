import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "../context/AuthContext";
import { App } from "../App";
import { apiClient } from "../services/apiClient";
import { formatINR, statusVariant } from "../components/UI";

function renderApp(initialPath = "/login") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("HNA Tracker Mobile-First & Single Login Suite", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders simplified HNA Tracker login screen with show/hide password toggle and no role clutter", async () => {
    renderApp("/login");
    expect(screen.getByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Username$/i)).toBeInTheDocument();
    const pwdInput = screen.getByLabelText(/^Password$/i) as HTMLInputElement;
    expect(pwdInput.type).toBe("password");

    fireEvent.click(screen.getByRole("button", { name: /Show password/i }));
    expect(pwdInput.type).toBe("text");
    fireEvent.click(screen.getByRole("button", { name: /Hide password/i }));
    expect(pwdInput.type).toBe("password");

    expect(screen.queryByText(/Synthetic Demo Accounts/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/HNA_1234/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText(/Enter your username/i)).toBeInTheDocument();
  });

  it("redirects unauthenticated access to /login", () => {
    renderApp("/customers");
    expect(screen.getByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
  });

  it("renders mobile bottom navigation and drawer for authenticated session without User Management", async () => {
    const mockUser = {
      id: 1,
      username: "HNA_TRACKER",
      email: "hna-tracker@pothys-hna.local",
      full_name: "HNA Tracker Operator",
      is_active: true,
      roles: [{ id: 1, code: "super_admin", name: "Super Admin" }],
      permissions: ["dashboard.view"],
      created_at: "2026-12-05T00:00:00Z",
    };

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/events")) return { data: [] } as any;
      if (url.startsWith("/branches")) return { data: [] } as any;
      if (url.startsWith("/reports/dashboard")) {
        return {
          data: {
            event: null,
            kpis: {
              total_target: 1000,
              total_invited: 8,
              personal_invitations: 8,
              confirmed_customers: 4,
              pending_responses: 3,
              followups_completed: 8,
              unmatched_inviters: 0,
              attendance_total_unique: 5,
              day1_attended: 4,
              day2_attended: 2,
              gold_weight: 100,
              diamond_cts: 2,
              silver_weight: 50,
              purchase_count: 1,
              eligible_purchase_count: 1,
              eligible_purchase_amount: 645000,
              cross_branch_purchase_count: 1,
              incentive_policy_enabled: false,
              incentive_records_count: 1,
              incentive_total_calculated: null,
            },
            source_progress: [],
            branch_progress: [],
            employee_performance: [],
          },
        } as any;
      }
      return { data: [] } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/");
    const bottomNav = await screen.findByRole("navigation", { name: /Mobile Bottom Navigation/i });
    expect(bottomNav).toBeInTheDocument();
    expect(bottomNav).toHaveTextContent("Dashboard");
    expect(bottomNav).toHaveTextContent("Customers");
    expect(bottomNav).toHaveTextContent("Invites");
    expect(bottomNav).toHaveTextContent("Follow-ups");
    expect(bottomNav).toHaveTextContent("Attendance");
    expect(screen.queryByText(/User Management/i)).not.toBeInTheDocument();

    // Verify permanent Invite Progress by Source table with all 13 entries and 1000 total
    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();
    for (const src of [
      "Chromepet", "Padi", "PNM", "KPM", "Pondy", "TPJ", "SLM",
      "CBE", "TVL", "NGL", "TVM", "VLY", "Other marketing", "TOTAL",
    ]) {
      expect(screen.getByText(src)).toBeInTheDocument();
    }
    expect(screen.getAllByText("1000").length).toBeGreaterThanOrEqual(1);

    // Open mobile drawer and verify simplified 8-section navigation + Logout
    fireEvent.click(screen.getByRole("button", { name: /Open navigation menu/i }));
    expect(await screen.findByText(/HNA Tracker Menu/i)).toBeInTheDocument();
    expect(screen.getAllByText("Purchases").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Reports").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Settings").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole("button", { name: /Logout/i }).length).toBeGreaterThanOrEqual(1);
  });

  it("formats INR currency and badge variants accurately", () => {
    expect(formatINR(645000)).toContain("6,45,000");
    expect(statusVariant("Confirmed")).toBe("success");
    expect(statusVariant("ambiguous")).toBe("warning");
    expect(statusVariant("ineligible_outside_dates")).toBe("danger");
  });
});
