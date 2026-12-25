# Azure OpenAI

Azure OpenAI serves OpenAI models from a resource in your own Azure
subscription, billed to that subscription. Lodge talks to it through the
resource's v1 endpoint, which speaks the OpenAI protocol, so it behaves like
any other OpenAI-compatible provider here with two differences: the API base
is yours, and models are addressed by **deployment name**.

## Getting a key and endpoint

1. In the Azure portal, open your Azure OpenAI (or Azure AI Foundry) resource.
2. Under **Keys and Endpoint**, copy **KEY 1** and the endpoint host, for
   example `https://example-prod.openai.azure.com/`.
3. The API base for Lodge is that host plus `openai/v1`:
   `https://example-prod.openai.azure.com/openai/v1`.
4. Deploy the models you want (for example a `gpt-5.6` deployment named
   `gpt-5-6`) under **Deployments**. The deployment name is what Lodge calls.

## Adding the key to Lodge

**Option A (admin panel)**: go to **Admin → Providers**, find the
**Azure OpenAI** card, click **Edit**, paste the key and the API base, and
save. Both are required: there is no default endpoint for Azure.

**Option B (.env)**:

```shell
LODGE_PROVIDER_AZURE_OPENAI_API_KEY=<resource key>
LODGE_PROVIDER_AZURE_OPENAI_API_BASE=https://<resource>.openai.azure.com/openai/v1
```

Then restart the API service.

Lodge accepts only `https` bases under `openai.azure.com`,
`cognitiveservices.azure.com` or `services.ai.azure.com`.

## Model notes

Azure has no public catalogue of your deployments, so **Reload** on the
Models page does not discover them. Add each deployment in
**Admin → Models** with provider **Azure OpenAI** and the deployment name as
the model id, then enable it. Embedding deployments work the same way.

A tenant that brings its own Azure resource enters its key and base in
**Tenant Config**; customer-funded AI can name `azure_openai` as the
provider.

## Billing

Azure bills the subscription that owns the resource per token, at the model's
Azure list price. Lodge counts tokens per user in **Admin → Model Usage**; use
Azure Cost Management for the invoice.

## Troubleshooting

**"Provider has no api_base".** Azure needs the resource endpoint; a key
alone does not configure it.

**404 on a model.** The model id must be the deployment name, not the
underlying model name, and the deployment must exist in the resource the
base points at.

**"host is not under a azure_openai domain".** The base must be your
resource's own host, for example `https://<resource>.openai.azure.com/openai/v1`.
