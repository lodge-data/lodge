import { defineMessage } from "@/lib/i18n";

/** Copy for reviewing and starting resolution runs across two projects. */
export const CROSS_PROJECT_TEXT = {
  anotherProject: defineMessage(
    "resolution.cross_project.another_project",
    "another project",
  ),
  chooseLinkKind: defineMessage(
    "resolution.cross_project.choose_link_kind",
    "Choose a link kind",
  ),
  chooseProject: defineMessage(
    "resolution.cross_project.choose_project",
    "Choose a project",
  ),
  crossProjectMatch: defineMessage(
    "resolution.cross_project.cross_project_match",
    "Cross-project match",
  ),
  inProject: defineMessage(
    "resolution.cross_project.in_project",
    "In {project}",
  ),
  linkDescription: defineMessage(
    "resolution.cross_project.link_description",
    "This will link {source} to {record} in {project}. Neither record is merged or changed. The decision is recorded in the audit trail.",
  ),
  linkKind: defineMessage(
    "resolution.cross_project.link_kind",
    "Link kind",
  ),
  linkRecords: defineMessage(
    "resolution.cross_project.link_records",
    "Link records",
  ),
  linkTitle: defineMessage(
    "resolution.cross_project.link_title",
    "Link these records?",
  ),
  linkTo: defineMessage(
    "resolution.cross_project.link_to",
    "Link to {project}",
  ),
  linkedIn: defineMessage(
    "resolution.cross_project.linked_in",
    "Linked in {project}",
  ),
  linkedTo: defineMessage(
    "resolution.cross_project.linked_to",
    "Linked to {record} in {project}",
  ),
  identifiersOnlyUnavailable: defineMessage(
    "resolution.cross_project.identifiers_only_unavailable",
    "Not available when matching another project. A cross-project run finds pairs by name and needs a scoring path that decides them.",
  ),
  matchOther: defineMessage(
    "resolution.cross_project.match_other",
    "Match against another project",
  ),
  matchOtherDetail: defineMessage(
    "resolution.cross_project.match_other_detail",
    "Compare this project's {type} records with another project's. A match becomes a link of a kind you choose. Records are never merged across projects.",
  ),
  matchOtherWith: defineMessage(
    "resolution.cross_project.match_other_with",
    "Match against {project} with {link}",
  ),
  noLinkKind: defineMessage(
    "resolution.cross_project.no_link_kind",
    "This project has no link kind from {type} into that project. Add one in the schema first.",
  ),
  notTheSame: defineMessage(
    "resolution.cross_project.not_the_same",
    "Not the same",
  ),
  outcome: defineMessage("resolution.cross_project.outcome", "Outcome"),
  otherProject: defineMessage(
    "resolution.cross_project.other_project",
    "Other project",
  ),
  recordsLinked: defineMessage(
    "resolution.cross_project.records_linked",
    "Records linked",
  ),
  rightEntityIn: defineMessage(
    "resolution.cross_project.right_entity_in",
    "Right entity · in {project}",
  ),
  startLinks: defineMessage(
    "resolution.cross_project.start_links",
    "Starting the run may automatically link records that meet this contract. Uncertain matches go to review.",
  ),
};
