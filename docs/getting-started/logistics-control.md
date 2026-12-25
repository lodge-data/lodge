---
title: Explore Logistics Control
description: See how a team can use Lodge to understand and act on a delivery problem.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Explore Logistics Control

A delivery problem can put production at risk. Logistics Control is an example app built in Lodge that brings the shipment, supplier, receiving facility, and recovery choices into one view. The example uses fictional data.

## Find the problem

The app shows delivery alerts and the routes they affect. Select an alert to see the shipment, the expected delay, the units exposed, and the people and places involved.

<AnnotatedScreenshot
  src="/img/getting-started/logistics-control-current.png?v=7f1e0249f53e"
  alt="Logistics Control showing a delivery alert, the affected route, and its details."
  caption="Select the image to open it full size."
  callouts={[]}
/>

Map data: [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), served by [OpenFreeMap](https://openfreemap.org).

## Review a recovery plan

For the example alert, the original plan projects a 72-hour delay and 8,400 units exposed. The prepared El Paso recovery plan projects a 24-hour delay and 2,400 units exposed. The app lets the operator choose **Reroute via El Paso**, see the changed plan, and restore the original route.

<AnnotatedScreenshot
  src="/img/getting-started/logistics-rerouted-current.png?v=7805d81bdeb3"
  alt="Logistics Control after choosing the El Paso recovery plan."
  caption="Select the image to open it full size."
  callouts={[]}
/>

These numbers are part of the fictional scenario, not measured customer results. The tutorial shows how the action updates the work in Lodge and how to inspect its history and source information.

## Build it yourself

The [Logistics Control tutorial](./guided-walkthrough.md) starts with four downloadable files. You upload them, review a proposed plan, build the app with Chat, and try the recovery action. The time required depends on your setup and the build. [Create a free workspace](./create-free-workspace.md) first if you do not have one.

Ready to work on your own idea? Follow [Set up Lodge](./set-up-lodge.md), or browse [more use cases](https://joinlodge.com/use-cases.html).
