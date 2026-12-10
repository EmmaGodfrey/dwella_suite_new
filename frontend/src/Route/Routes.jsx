// Screen modules load when their route is opened.
import { lazy } from "react";
import { Navigate } from "react-router-dom";
const Billing = lazy(() => import("../Components/Billing"));
const InvoiceDetail = lazy(() => import("../Components/Billing/InvoiceDetail"));
const Settings = lazy(() => import("../Components/Settings"));
const LegacySettings = lazy(() => import("../Components/Settings").then((module) => ({ default: module.LegacySettings })));
const Transactions = lazy(() => import("../Components/Platform/Transactions"));
const Messages = lazy(() => import("../Components/Messages"));
const Dashboard = lazy(() => import("../Components/Dashboard"));
const LeaseDetail = lazy(() => import("../Components/Leases/LeaseDetail"));
const Leases = lazy(() => import("../Components/Leases"));
const Maintenance = lazy(() => import("../Components/Maintenance"));
const RequestDetail = lazy(() => import("../Components/Maintenance/RequestDetail"));
const Tenants = lazy(() => import("../Components/Tenants"));
const Receipt = lazy(() => import("../Components/Billing/Receipt"));
const Receipts = lazy(() => import("../Components/Billing/Receipts"));
const Reports = lazy(() => import("../Components/Reports"));
const Setup = lazy(() => import("../Components/Setup"));
const Properties = lazy(() => import("../Components/Properties"));
const Team = lazy(() => import("../Components/Team"));
const BetaSignups = lazy(() => import("../Components/BetaSignups"));
const Users = lazy(() => import("../Components/Platform/Users"));
const UserDetail = lazy(() => import("../Components/Platform/UserDetail"));
const IdentityChecks = lazy(() => import("../Components/Platform/IdentityChecks"));
const Workspaces = lazy(() => import("../Components/Platform/Workspaces"));
const WorkspaceDetail = lazy(() => import("../Components/Platform/WorkspaceDetail"));
const AuditLog = lazy(() => import("../Components/Platform/AuditLog"));
const Outreach = lazy(() => import("../Components/Outreach"));
const OutreachContact = lazy(() => import("../Components/Outreach/ContactDetail"));
const OutreachSequences = lazy(() => import("../Components/Outreach/Sequences"));
const OutreachReview = lazy(() => import("../Components/Outreach/ReviewQueue"));
const OutreachOutbox = lazy(() => import("../Components/Outreach/Outbox"));
const PortalLease = lazy(() => import("../Components/Portal/MyLease"));
const PortalMaintenance = lazy(() => import("../Components/Portal/Maintenance"));
const PortalPayments = lazy(() => import("../Components/Portal/Payments"));
const PortalStatement = lazy(() => import("../Components/Portal/Statement"));
const Payouts = lazy(() => import("../Components/Billing/Payouts"));
const PaymentProofs = lazy(() => import("../Components/Billing/PaymentProofs"));
const PortalReceipt = lazy(() => import("../Components/Portal/Receipt"));
const PortalRepairDetail = lazy(() => import("../Components/Portal/RepairDetail"));
import ForTenant from "./ForTenant";

export const routes = [
  { path: "/messages", title: "Messages", Component: <Messages /> },
  { path: "/admin/messages", title: "Messages", Component: <Messages /> },
  { path: "/settings", title: "Settings", Component: <Settings /> },
  { path: "/billing/receiving-details", Component: <LegacySettings tab="billing" /> },
  { path: "/admin/settings", Component: <LegacySettings tab="assistant" /> },
  { path: "/admin/transactions", title: "Transactions", Component: <Transactions /> },
  { path: "/admin/outreach/contacts/:id", Component: <OutreachContact /> },
  { path: "/admin/outreach/sequences", Component: <OutreachSequences /> },
  { path: "/admin/outreach/review", Component: <OutreachReview /> },
  { path: "/admin/outreach/outbox", Component: <OutreachOutbox /> },
  { path: "/admin/outreach/settings", Component: <LegacySettings tab="outreach" /> },
  { path: "/admin/outreach", Component: <Outreach /> },
  { path: "/admin/audit-log", title: "Audit log", Component: <AuditLog /> },
  { path: "/workspace/dashboard", title: "Dashboard", Component: <Dashboard /> },
  { path: "/admin/workspaces", title: "Workspaces", Component: <Workspaces /> },
  { path: "/admin/workspaces/:id", title: "Workspace detail", Component: <WorkspaceDetail /> },
  { path: "/admin/identity-checks", title: "Identity checks", Component: <IdentityChecks /> },
  { path: "/admin/users", title: "Users", Component: <Users /> },
  { path: "/admin/users/:id", title: "User detail", Component: <UserDetail /> },
  { path: "/setup", title: "Get started", Component: <Setup /> },
  { path: "/billing/payouts", title: "Payouts", Component: <ForTenant tenant={<PortalPayments />}><Payouts /></ForTenant> },
  { path: "/billing/statement", title: "Statement", Component: <ForTenant tenant={<PortalStatement />}><Navigate to="/billing" replace /></ForTenant> },
  { path: "/billing/payment-proofs", title: "Payment proofs", Component: <ForTenant tenant={<PortalPayments />}><PaymentProofs /></ForTenant> },
  { path: "/billing/receipts", title: "Receipts", Component: <ForTenant tenant={<PortalPayments />}><Receipts /></ForTenant> },
  { path: "/billing/receipts/:id", title: "Receipt", Component: <ForTenant tenant={<PortalReceipt />}><Receipt /></ForTenant> },
  {
    path: `/dashboard`,
    title: "Dashboard",
    description: "Portfolio health, occupancy, rent roll, and current work.",
    Component: <Dashboard />,
  },
  {
    path: `/properties`,
    title: "Properties",
    description: "Search, filter, and grow the property portfolio.",
    Component: <Properties />,
  },
  {
    path: `/tenants`,
    title: "Tenants",
    description: "Tenant CRM, occupancy records, and communication history.",
    Component: <Tenants />,
  },
  { path: "/team", title: "Team", description: "Who works on which properties.", Component: <Team /> },
  {
    path: `/leases`,
    title: "Leases",
    description: "Lease terms, renewals, deposits, and documents.",
    Component: <ForTenant tenant={<PortalLease />}><Leases /></ForTenant>,
  },
  {
    path: `/leases/:id`,
    title: "Lease",
    description: "Lease terms and history.",
    Component: <ForTenant tenant={<PortalLease />}><LeaseDetail /></ForTenant>,
  },
  {
    path: `/billing`,
    title: "Billing",
    description: "Rent invoices, collections, balances, and payment tracking.",
    Component: <ForTenant tenant={<PortalPayments />}><Billing /></ForTenant>,
  },
  {
    path: `/billing/invoices/:id`,
    title: "Invoice",
    description: "Invoice lines, payments, and balance.",
    Component: <ForTenant tenant={<PortalPayments />}><InvoiceDetail /></ForTenant>,
  },
  {
    path: `/maintenance`,
    title: "Maintenance",
    description: "Work orders, vendors, approvals, and service tracking.",
    Component: <ForTenant tenant={<PortalMaintenance />}><Maintenance /></ForTenant>,
  },
  {
    path: `/maintenance/:id`,
    title: "Maintenance request",
    description: "Progress, conversation and scheduling for one repair.",
    Component: <ForTenant tenant={<PortalRepairDetail />}><RequestDetail /></ForTenant>,
  },
  {
    path: `/reports`,
    title: "Reports",
    description: "Portfolio, arrears, occupancy, and owner reporting.",
    Component: <Reports />,
  },
  {
    path: `/beta-signups`,
    title: "Beta signups",
    description: "Review applicants and coordinate beta onboarding.",
    Component: <BetaSignups />,
  },
  {
    path: `/profile`,
    title: "Profile",
    description: "Account details, identity verification, and profile photo.",
    Component: <LegacySettings tab="account" />,
  },
  {
    path: `/security`,
    title: "Security",
    description: "Two-factor authentication and account protection.",
    Component: <LegacySettings tab="security" />,
  },
];
