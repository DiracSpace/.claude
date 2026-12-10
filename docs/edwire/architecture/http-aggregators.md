# HttpAggregators

An HttpAggregator is an ASP.NET Core REST API that sits between the Applications and the gRPC Services. It holds **no business data of its own**.

| Aggregator | Repository | Serves |
| --- | --- | --- |
| `EG.HttpAggregators.Management` | eg-platform-saas | Platform administration and management Applications |
| `EG.HttpAggregators.Tenant` | eg-platform-saas | Tenant-facing Applications, including the Ed-Fi Admin and Enrollment Admin screens |
| `EG.HttpAggregators.CloudEvents` | eg-platform-saas | Inbound and outbound CloudEvents traffic |
| `EG.HttpAggregators.Enrollment` | eg-platform-enrollment | The Enrollment Application |

## Where things are inside one

| Concern | Location |
| --- | --- |
| Endpoints | `Controllers/v1`, `Controllers/v2`; versioned by folder |
| gRPC clients | Registered in `Startup.cs` with `AddGrpcClient<T>`. Service addresses come from an options class such as `ServicesOptions`. |
| Contracts | `Proto/v1/*.proto`: **copies** of the owning service's protos |
| Response shaping and masking | `Extensions/<Area>/*Extensions.cs` (for example `MaskSecrets()` on connection, instance and client models) and AutoMapper profiles |
| Authorization | Policy-based; look for the authorization setup and per-controller attributes |

## Pitfalls

- **Same name, different code.** A controller named after a product (for example `EdFiAdminController`) is **not** the product's gRPC Service. Verify behavior in both.
- **Duplicate controllers.** Two aggregators can expose similar endpoints for the same service, with different masking or authorization. Check which aggregator the Application calls.
- **Stale contract copies.** When a proto changes in a service, every aggregator copy must change too. A field missing in an aggregator often means its copy is stale.
