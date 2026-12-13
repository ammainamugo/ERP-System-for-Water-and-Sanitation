import React, { lazy, Suspense } from "react";
import { AskHost } from "./components/AskHost";
import ReactDOM from "react-dom/client";
import { get } from "./api";
import { BrowserRouter, Route, Routes, Navigate } from "react-router-dom";
import "./styles.css";
import DirectionsHost from "./cis/dirhost";
import Sidebar, { useSidebarMode } from "./Sidebar";
import { ToastProvider } from "./notify";
import { UploadProvider } from "./uploadQueue";
import { Routes as R2, Route as Rt } from "react-router-dom";
import { AuthProvider } from "./auth";
import { useLocation } from "react-router-dom";
import { useEffect } from "react";
import { locate } from "./Sidebar";
import { BRAND } from "./brand";

// pages load on demand: the first screen downloads only what it shows
const Repairs = lazy(() => import("./cis/Repairs"));
const Marketing = lazy(() => import("./cis/Marketing"));
const AccountAdjustments = lazy(() => import("./cis/Adjustments"));
const SewerWorks = lazy(() => import("./cis/SewerWorks"));
const M2C = lazy(() => import("./cis/M2C").then((m) => ({ default: m.M2CDashboard })));
const MyApprovals = lazy(() => import("./cis/M2C").then((m) => ({ default: m.MyApprovals })));
const FieldJobs = lazy(() => import("./cis/M2C").then((m) => ({ default: m.FieldJobs })));
const InvoiceRegister = lazy(() => import("./cis/M2C").then((m) => ({ default: m.InvoiceRegister })));
const CrmTickets = lazy(() => import("./crm/Tickets"));
const CrmTasks = lazy(() => import("./crm/Tickets").then((m) => ({ default: m.MyTasks })));
const CrmOutages = lazy(() => import("./crm/Tickets").then((m) => ({ default: m.Outages })));
const CrmDashboard = lazy(() => import("./crm/Dashboard"));
const CrmReports = lazy(() => import("./crm/Dashboard").then((m) => ({ default: m.CrmReports })));
const CrmSettings = lazy(() => import("./crm/Settings"));
const Dashboard = lazy(() => import("./pages/Dashboard"));
const Uploads = lazy(() => import("./pages/Uploads"));
const MonthlyData = lazy(() => import("./pages/MonthlyData"));
const Validation = lazy(() => import("./pages/Validation"));
const BillingReport = lazy(() => import("./pages/BillingReport"));
const SalesSummary = lazy(() => import("./pages/SalesSummary"));
const Collections = lazy(() => import("./pages/Collections"));
const Adjustments = lazy(() => import("./pages/Adjustments"));
const Volumes = lazy(() => import("./pages/Volumes"));
const NonPaying = lazy(() => import("./pages/NonPaying"));
const Aging = lazy(() => import("./pages/Aging"));
const BillingAnalysis = lazy(() => import("./pages/BillingAnalysis"));
const WeeklyBilling = lazy(() => import("./pages/WeeklyBilling"));
const SewerMethods = lazy(() => import("./pages/SewerMethods"));
const Tariffs = lazy(() => import("./pages/Tariffs"));
const Account = lazy(() => import("./pages/Account"));
const Documents = lazy(() => import("./pages/Documents"));
const Waris = lazy(() => import("./pages/Waris"));
const AuditLog = lazy(() => import("./pages/AuditLog"));
const Settings = lazy(() => import("./pages/Settings"));
const PerfOverview = lazy(() => import("./perf/Overview"));
const PerfDashboard = lazy(() => import("./perf/Dashboard"));
const BudgetPage = lazy(() => import("./perf/Budget"));
const Monitoring = lazy(() => import("./perf/Monitoring"));
const Statements = lazy(() => import("./perf/Statements"));
const Ledger = lazy(() => import("./perf/Ledger"));
const Posting = lazy(() => import("./perf/Posting"));               // v4.14
const GeneralLedger = lazy(() => import("./perf/GeneralLedger"));
const Cash = lazy(() => import("./pages/Cash"));
const Payables = lazy(() => import("./pages/Payables"));
const Receivables = lazy(() => import("./pages/Receivables"));
const FixedAssets = lazy(() => import("./pages/FixedAssets"));
const Inventory = lazy(() => import("./pages/Inventory"));
const Fleet = lazy(() => import("./pages/Fleet"));
const People = lazy(() => import("./pages/People"));
const Insight = lazy(() => import("./pages/Insight"));
const Backups = lazy(() => import("./pages/Backups"));
const PhaseGates = lazy(() => import("./pages/PhaseGates"));
const Operations = lazy(() => import("./pages/Operations"));
const MyMaterials = lazy(() => import("./pages/Inventory").then((m) => ({ default: m.MyMaterials })));
const Tax = lazy(() => import("./pages/Tax"));
const Procurement = lazy(() => import("./pages/Procurement"));
const MyCommittees = lazy(() => import("./pages/Procurement").then((m) => ({ default: m.MyCommittees })));
const MyAdvances = lazy(() => import("./pages/Receivables").then((m) => ({ default: m.MyAdvances })));
const BudgetControl = lazy(() => import("./pages/BudgetControl"));
const Requisitions = lazy(() => import("./pages/BudgetControl").then((m) => ({ default: m.Requisitions })));
const MyImprests = lazy(() => import("./pages/Cash").then((m) => ({ default: m.MyImprests })));
const ApprovalsInbox = lazy(() => import("./pages/Approvals"));
const Security = lazy(() => import("./admin/Security"));
const Records = lazy(() => import("./pages/Records"));
const Integrations = lazy(() => import("./pages/Integrations"));
const Etims = lazy(() => import("./pages/Integrations").then((m) => ({ default: m.Etims })));   // v4.18
const DataEntry = lazy(() => import("./perf/DataEntry"));
const PerfSettings = lazy(() => import("./perf/Settings"));
const Prep = lazy(() => import("./perf/Prep"));
const PrepDept = lazy(() => import("./perf/PrepDept"));
const BudgetActuals = lazy(() => import("./perf/BudgetActuals"));
const CisAccounts = lazy(() => import("./cis/Accounts"));
const CisReadings = lazy(() => import("./cis/Readings"));
const BillingRun = lazy(() => import("./cis/BillingRun"));
const Invoices = lazy(() => import("./cis/Invoices"));
const CisSettings = lazy(() => import("./cis/Settings"));
const Field = lazy(() => import("./cis/Field"));
const Portal = lazy(() => import("./portal/Portal"));
const Admin = lazy(() => import("./admin/Admin"));
const Meters = lazy(() => import("./cis/Meters"));
const MeterMap = lazy(() => import("./cis/MeterMap"));
const Customers = lazy(() => import("./cis/Customers"));
const Payments = lazy(() => import("./cis/Payments"));
const Refunds = lazy(() => import("./cis/Payments").then((m) => ({ default: m.Refunds })));
const Debt = lazy(() => import("./cis/Debt"));
const RevCockpit = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.RevenueCockpit })));
const MoneyCases = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.MoneyCases })));
const Recon = lazy(() => import("./cis/Ledger").then((m) => ({ default: m.StatementRecon })));
const CashOffice = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.CashOffice })));
const Deposits = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.DepositRegister })));
const IntCases = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.IntegrityCases })));
const Guarantee = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.GuaranteeCredits })));
const Comms = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.CommsHub })));
const CodeDesk = lazy(() => import("./cis/CodeDesk"));
const Apps = lazy(() => import("./pages/Apps"));
const RouteBooks = lazy(() => import("./cis/Workforce").then((m) => ({ default: m.RouteBooks })));
const MobileAdmin = lazy(() => import("./cis/Workforce").then((m) => ({ default: m.MobileAdmin })));
const Access = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.AccessGovernance })));
const VerifyReceipt = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.VerifyReceipt })));
const PayerConsent = lazy(() => import("./cis/Integrity").then((m) => ({ default: m.PayerConsent })));
const CollWorkbench = lazy(() => import("./cis/Collections").then((m) => ({ default: m.CollectionsWorkbench })));
const CollOrders = lazy(() => import("./cis/Collections").then((m) => ({ default: m.OrdersBoard })));
const CollArrangements = lazy(() => import("./cis/Collections").then((m) => ({ default: m.Arrangements })));
const CollDashboard = lazy(() => import("./cis/Collections").then((m) => ({ default: m.CollectionsDashboard })));
const CollPolicy = lazy(() => import("./cis/Collections").then((m) => ({ default: m.CollectionsPolicy })));
const Connections = lazy(() => import("./cis/Connections"));
const Requests = lazy(() => import("./cis/Requests"));
const AccountAudit = lazy(() => import("./cis/AccountAudit"));
const PortalUsers = lazy(() => import("./cis/PortalSchemes").then((m) => ({ default: m.PortalUsers })));
const AuditTrail = lazy(() => import("./admin/AuditTrail"));
const PaymentExceptions = lazy(() => import("./cis/PaymentExceptions"));

function PageLoading() {
  return <div className="page-loading"><span className="spinner" /> Loading…</div>;
}

/** "Billing › Invoices" above the page title, and the same in the browser tab. */
function Crumb() {
  const { pathname } = useLocation();
  const at = pathname === "/" ? null : locate(pathname);
  useEffect(() => { document.title = at ? `${at.label} · ${BRAND.title}` : BRAND.title; }, [at?.label]);
  if (!at) return null;
  return <div className="crumb"><span>{at.group.label}</span><span className="sep">›</span><b>{at.label}</b></div>;
}

function App() {
  const { mode, toggle } = useSidebarMode();
  return (
    <div className={`shell ${mode === "rail" ? "is-rail" : ""}`}>
      <Sidebar mode={mode} toggle={toggle} />
      <main className="main">
        <Crumb />
        <Suspense fallback={<PageLoading />}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/uploads" element={<Uploads />} />
          <Route path="/monthly" element={<MonthlyData />} />
          <Route path="/validation" element={<Validation />} />
          <Route path="/validation/:runId" element={<Validation />} />
          <Route path="/account" element={<Account />} />
          <Route path="/account/:acc" element={<Account />} />
          <Route path="/documents" element={<Documents />} />
          <Route path="/reports/billing" element={<BillingReport />} />
          <Route path="/reports/sales" element={<SalesSummary />} />
          <Route path="/reports/collections" element={<Collections />} />
          <Route path="/reports/adjustments" element={<Adjustments />} />
          <Route path="/reports/volumes" element={<Volumes />} />
          <Route path="/reports/aging" element={<Aging />} />
          <Route path="/reports/nonpaying" element={<NonPaying />} />
          <Route path="/analysis/billing" element={<BillingAnalysis />} />
          <Route path="/reports/weekly" element={<WeeklyBilling />} />
          <Route path="/config/tariffs" element={<Tariffs />} />
          <Route path="/config/sewer-methods" element={<SewerMethods />} />
          <Route path="/waris/:key" element={<Waris />} />
          <Route path="/audit" element={<AuditLog />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/perf" element={<PerfOverview />} />
          <Route path="/perf/dash/:dept" element={<PerfDashboard />} />
          <Route path="/budget" element={<BudgetPage />} />
          <Route path="/budget/prep" element={<Prep />} />
          <Route path="/budget/prep/:cid/:dept" element={<PrepDept />} />
          <Route path="/budget/actuals" element={<BudgetActuals />} />
          <Route path="/budget/monitoring" element={<Monitoring />} />
          <Route path="/budget/control" element={<BudgetControl />} />
          <Route path="/budget/requisitions" element={<Requisitions />} />
          <Route path="/budget/statements" element={<Statements />} />
          <Route path="/budget/gl" element={<Ledger />} />
          <Route path="/budget/posting" element={<Posting />} />
          <Route path="/finance/ledger" element={<GeneralLedger />} />
          <Route path="/finance/cash" element={<Cash />} />
          <Route path="/finance/payables" element={<Payables />} />
          <Route path="/finance/receivables" element={<Receivables />} />
          <Route path="/finance/fixed-assets" element={<FixedAssets />} />
          <Route path="/finance/inventory" element={<Inventory />} />
          <Route path="/fleet" element={<Fleet />} />
          <Route path="/people" element={<People />} />
          <Route path="/insight" element={<Insight />} />
          <Route path="/admin/backups" element={<Backups />} />
          <Route path="/admin/phase-gates" element={<PhaseGates />} />
          <Route path="/operations" element={<Operations />} />
          <Route path="/my/materials" element={<MyMaterials />} />
          <Route path="/finance/tax" element={<Tax />} />
          <Route path="/procurement" element={<Procurement />} />
          <Route path="/my/committees" element={<MyCommittees />} />
          <Route path="/my/advances" element={<MyAdvances />} />
          <Route path="/my/imprests" element={<MyImprests />} />
          <Route path="/approvals" element={<ApprovalsInbox />} />
          <Route path="/admin/security" element={<Security />} />
          <Route path="/records" element={<Records />} />
          <Route path="/integrations" element={<Integrations />} />
          <Route path="/etims" element={<Etims />} />
          <Route path="/perf/budget" element={<Navigate to="/budget" replace />} />
          <Route path="/perf/monitoring" element={<Navigate to="/budget/monitoring" replace />} />
          <Route path="/perf/statements" element={<Navigate to="/budget/statements" replace />} />
          <Route path="/perf/entry" element={<DataEntry />} />
          <Route path="/perf/settings" element={<PerfSettings />} />
          <Route path="/cis/accounts" element={<CisAccounts />} />
          <Route path="/cis/accounts/:acc" element={<CisAccounts />} />
          <Route path="/cis/readings" element={<CisReadings />} />
          <Route path="/cis/m2c" element={<M2C />} />
          <Route path="/cis/approvals" element={<MyApprovals />} />
          <Route path="/cis/field-jobs" element={<FieldJobs />} />
          <Route path="/cis/invoice-register" element={<InvoiceRegister />} />
          <Route path="/cis/billing" element={<BillingRun />} />
          <Route path="/cis/invoices" element={<Invoices />} />
          <Route path="/cis/adjustments" element={<AccountAdjustments />} />
          <Route path="/cis/settings" element={<CisSettings />} />
          <Route path="/cis/meters" element={<Meters />} />
          <Route path="/cis/repairs" element={<Repairs />} />
          <Route path="/cis/marketing" element={<Marketing />} />
          <Route path="/cis/sewer-works" element={<SewerWorks />} />
          <Route path="/cis/map" element={<MeterMap />} />
          <Route path="/cis/customers" element={<Customers />} />
          <Route path="/cis/payments" element={<Payments />} />
          <Route path="/cis/payments/exceptions" element={<PaymentExceptions />} />
          <Route path="/cis/refunds" element={<Refunds />} />
          <Route path="/cis/debt" element={<Debt />} />
          <Route path="/cis/disconnections" element={<Navigate to="/cis/collections/orders" replace />} />
          <Route path="/cis/integrity" element={<RevCockpit />} />
          <Route path="/cis/integrity-cases" element={<IntCases />} />
          <Route path="/cis/money-cases" element={<MoneyCases />} />
          <Route path="/cis/reconciliation" element={<Recon />} />
          <Route path="/cis/cash-office" element={<CashOffice />} />
          <Route path="/cis/deposits" element={<Deposits />} />
          <Route path="/cis/guarantee" element={<Guarantee />} />
          <Route path="/cis/comms" element={<Comms />} />
          <Route path="/admin/access" element={<Access />} />
          <Route path="/admin/mobile" element={<MobileAdmin />} />
          <Route path="/apps" element={<Apps />} />
          <Route path="/cis/sms" element={<CodeDesk />} />
          <Route path="/cis/route-books" element={<RouteBooks />} />
          <Route path="/cis/payments/adjustments" element={<Navigate to="/cis/money-cases?tab=posted" replace />} />
          <Route path="/cis/collections" element={<CollWorkbench />} />
          <Route path="/cis/collections/orders" element={<CollOrders />} />
          <Route path="/cis/collections/arrangements" element={<CollArrangements />} />
          <Route path="/cis/collections/dashboard" element={<CollDashboard />} />
          <Route path="/cis/collections/policy" element={<CollPolicy />} />
          <Route path="/cis/connections" element={<Connections />} />
          <Route path="/cis/requests" element={<Requests />} />
          <Route path="/cis/account-audit" element={<AccountAudit />} />
          <Route path="/cis/portal-users" element={<PortalUsers />} />
          <Route path="/cis/schemes" element={<Navigate to="/settings?tab=places" replace />} />
          <Route path="/crm" element={<CrmDashboard />} />
          <Route path="/crm/tickets" element={<CrmTickets />} />
          <Route path="/crm/tasks" element={<CrmTasks />} />
          <Route path="/crm/outages" element={<CrmOutages />} />
          <Route path="/crm/reports" element={<CrmReports />} />
          <Route path="/crm/settings" element={<CrmSettings />} />
          <Route path="/admin" element={<Admin />} />
          <Route path="/admin/audit" element={<AuditTrail />} />
        </Routes>
        </Suspense>
      </main>
    </div>
  );
}

/** v4.7: the customer portal and the phone apps run on their own ports; links on the back office send the browser there. */
function GoTo({ to }: { to: "portal" | "staff" }) {
  useEffect(() => {
    get<any>("/public/access-points").then((u) => {
      const base = u[to].url;
      window.location.replace(to === "portal" ? base + window.location.pathname + window.location.search : base + "/");
    }).catch(() => undefined);
  }, [to]);
  return <PageLoading />;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ToastProvider>
        <DirectionsHost />
        <AskHost />
        <UploadProvider>
          <Suspense fallback={<PageLoading />}>
          <R2>
            <Rt path="/portal/*" element={<GoTo to="portal" />} />
            <Rt path="/verify/:code?" element={<VerifyReceipt />} />
            <Rt path="/consent/:token" element={<PayerConsent />} />
            <Rt path="*" element={
              <AuthProvider>
                <R2>
                  <Rt path="/field/*" element={<GoTo to="staff" />} />
                  <Rt path="*" element={<App />} />
                </R2>
              </AuthProvider>} />
          </R2>
          </Suspense>
        </UploadProvider>
      </ToastProvider>
    </BrowserRouter>
  </React.StrictMode>
);
