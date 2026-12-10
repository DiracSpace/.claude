# Search (Elastic Cloud)

`eg-terraform-elasticcloud` defines the Elastic Cloud deployments with Terraform. Applies run on Terraform Cloud.

| Concern | File |
| --- | --- |
| Deployments | `deployments.tf` |
| Index lifecycle | `ilm_policies.tf` |
| **Document structure (mappings)** | `index_templates.tf` |
| Network access | `traffic_filters.tf` |
| Read-only keys | `readonly_api_keys.tf` |
| OpenTelemetry ingest | `otlp_ingest.tf` |

## Mappings

- **Where they are.** Mappings are `jsonencode` locals in `index_templates.tf`, one local per document family (for example Validations results and DataSync). Each environment's index template resource reuses the same local, so all environments share one mapping definition.
- **What exists in a document.** Read the local for that family.
- **Who writes to the index.** Search the services in eg-platform-saas for the index name or template pattern. Writers are usually a gRPC Service or a Job.
- **Changing a field.** A change to the local alters every environment's template on the next apply. Existing indices keep the old mapping until they roll over or are reindexed.
