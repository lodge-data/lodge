---
title: Core concepts
description: Understand Lodge tenants, projects, assets, materializations, ontology, applications, and operations.
---

# Core concepts

Lodge uses a small set of concepts consistently across the interface, API, workers, applications, and agents.

## Tenant or workspace

The tenant is the isolation boundary for identity, settings, plan policy, provider access, object storage, and usage.
Every tenant-owned record carries tenant context, and physical object keys are scoped beneath the tenant prefix.

## Project

The project is the authorization and collaboration boundary for one body of work. Membership and roles grant project
capabilities. Data, ontology definitions, operations, pipelines, and applications belong to projects.

## Asset

An asset is a durable project resource such as a document, file, table, transform, network, publication, pipeline,
ontology workspace, or application. The asset ID is stable; content and execution evolve through snapshots, revisions,
or runs.

## Materialization and run

A materialization binds an output to the exact inputs and execution that produced it. A run records one attempt to
execute a transform, connector, mapping, pipeline, model task, or operation. Current state is convenient; run and
materialization history are the durable evidence.

## Ontology

The Ontology maps source data into typed objects, properties, and relationships. Operational types additionally define
lifecycle state. Operation types declare the governed ways objects can change.

## Application

An application presents project objects and actions as an operator workflow. App source is a project asset and runtime
data is requested through a scoped SDK bridge. The application does not become a second database or authorization
system.

## Provenance, citation, and audit

- **Provenance** connects sources, transformations, mappings, model steps, and outputs.
- **Citation** identifies the exact evidence presented for a claim.
- **Audit** records actor, context, request, and outcome for a controlled event.

## Branch

A project branch isolates supported changes from Main. Branch-aware reads combine inherited Main resources with
branch-owned changes while writes create or update only the correct scope.

## End-to-end flow

```text
External source or file
  → connector/upload asset
  → versioned table or document
  → transform or approved ontology mapping
  → objects and relationships
  → application, agent, or pipeline
  → governed operation
  → state transition, effect, and audit history
```
