import {
  IconBoxModel,
  IconBrain,
  IconCode,
  IconKey,
  IconLockAccess,
  IconLogin,
  IconMailForward,
  IconPlugConnected,
  IconShieldCheck,
  IconUserCheck,
  IconUserShare,
  IconUsers,
  IconUsersGroup,
  IconWebhook,
} from "@tabler/icons-react";
import { anyOf, markingOperator, systemOnly } from "./adminAccess";
import { defineText } from "@/lib/i18n";
import type { AdminNavGroup } from "./adminNav";
import { AI_SETTINGS_PATH } from "@/api/aiNotConfigured";

export const ACCESS_ADMIN_NAV_GROUP: AdminNavGroup = {
  title: defineText("Access"),
  entries: [
    {
      label: defineText("Users"),
      description: defineText("Manage accounts, admin privileges, and access"),
      path: "/admin/users",
      access: anyOf("tenant.user.read"),
      icon: IconUsers,
    },
    {
      label: defineText("Guests"),
      description: defineText("Outside people, linked records, and guardian consent"),
      path: "/admin/guests",
      access: anyOf("tenant.user.read"),
      icon: IconUsers,
    },
    {
      label: defineText("Invitations"),
      description: defineText(
        "Pre-approve people to sign in to this organization",
      ),
      path: "/admin/invitations",
      access: anyOf("tenant.user.manage"),
      icon: IconMailForward,
      requiredEntitlement: "sso",
    },
    {
      label: defineText("Signup requests"),
      description: defineText(
        "Accept verified signups as managed organizations without a card",
      ),
      path: "/admin/free-requests",
      access: systemOnly,
      icon: IconUserCheck,
    },
    {
      label: defineText("Groups"),
      description: defineText(
        "Org-wide groups; project admins grant them roles",
      ),
      path: "/admin/groups",
      access: anyOf("tenant.user.read"),
      icon: IconUsersGroup,
    },
    {
      label: defineText("Access Control"),
      description: defineText(
        "Roles, access rules, clearances, and access checks",
      ),
      path: "/admin/access-control",
      access: anyOf(
        "tenant.user.read",
        "access.rules.read",
        "access.check",
        "marking.vocabulary.read",
        "marking.vocabulary.write",
        "marking.authority.manage",
      ),
      icon: IconShieldCheck,
    },
    {
      label: defineText("Single sign-on"),
      description: defineText(
        "Connect this organization to its own identity provider",
      ),
      path: "/admin/tenant-sso",
      access: anyOf("tenant.settings.read"),
      requiredEntitlement: "sso",
      icon: IconLogin,
    },
    {
      label: defineText("SCIM provisioning"),
      description: defineText(
        "Map identity-provider groups to Lodge access, with drift report",
      ),
      path: "/admin/scim-mappings",
      access: anyOf("tenant.settings.read"),
      requiredEntitlement: "scim",
      icon: IconUserShare,
    },
    {
      label: defineText("Clearances"),
      description: defineText(
        "Clear people for, and classify data with, the markings you operate",
      ),
      path: "/admin/clearances",
      access: markingOperator,
      icon: IconLockAccess,
    },
    {
      label: defineText("API Keys"),
      description: defineText("Programmatic access tokens for integrations"),
      path: "/admin/api-keys",
      access: anyOf("tenant.credential.manage"),
      icon: IconKey,
    },
    {
      label: defineText("Embeds"),
      description: defineText("Read-only iframe embed tokens for publications"),
      path: "/admin/embeds",
      access: anyOf("tenant.integration.manage"),
      icon: IconCode,
    },
    {
      label: defineText("Webhooks"),
      description: defineText("Outbound event subscriptions"),
      path: "/admin/webhooks",
      access: anyOf("tenant.integration.manage"),
      icon: IconWebhook,
    },
    {
      label: defineText("AI"),
      description: defineText("Connect this organization's own chat and search models"),
      path: AI_SETTINGS_PATH,
      access: anyOf("tenant.settings.read"),
      icon: IconBrain,
    },
    {
      label: defineText("Providers"),
      description: defineText("Configured LLM and embedding providers"),
      path: "/admin/providers",
      access: systemOnly,
      icon: IconPlugConnected,
    },
    {
      label: defineText("Models"),
      description: defineText("Per-task model selection and overrides"),
      path: "/admin/models",
      access: systemOnly,
      icon: IconBoxModel,
    },
  ],
};
