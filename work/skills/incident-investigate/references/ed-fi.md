# Ed-Fi reference

Read this first when the problem involves Ed-Fi, an ODS/API, Ed-Fi Sync or PII obfuscation. Each line was found in a real investigation. Treat them as leads to check, not as facts about the instance in front of you.

## The API

- **Swagger:** `{base}/api/metadata/data/v3/resources/swagger.json`. On the public sandbox, `https://api.ed-fi.org/v7.3/api/` serves Data Model 5.2 (OpenAPI 3, `components.schemas`) and `https://api.ed-fi.org/v6.2/api/` serves Data Model 4.0 (Swagger 2.0, `definitions`). There is no public v7.3 sandbox on Data Model 4.0, so use the instance's own swagger.
- **Token:** `POST {base}/oauth/token` with `Authorization: Basic base64(client_id:client_secret)` and `grant_type=client_credentials`. Send `Authorization: Bearer {access_token}` after.
- **Resource URL:** `{base}/data/v3/ed-fi/{resource}`. Query by natural key, for example `students?studentUniqueId=...`.
- **A request body is not a SQL row.** Rows use PascalCase and carry `Id`, `StudentUSI` and the like. Request bodies are camelCase and must not contain `id` (400, "Resource identifiers cannot be assigned by the client").
- **POST on an existing natural key updates it.** To avoid touching a record, GET it first.

## Errors

- **409 `unresolved-reference`** names only the first reference that failed, and the order is not documented. A body with two bad references hides the second. Change one value per test: in one run a wrong program name gave `Program does not exist`, and fixing it gave `Student does not exist`.
- **Reference values are natural keys, not database ids.** A `programReference` is `educationOrganizationId` + `programName` + `programTypeDescriptor`. The `ProgramId` column (`SPED`) is not part of the reference.
- **Descriptors** are written `namespace#codeValue`, for example `uri://ed-fi.org/ProgramTypeDescriptor#Special Education`. The database stores only `DescriptorId`: resolve it with `SELECT DescriptorId, Namespace, CodeValue FROM edfi.Descriptor WHERE DescriptorId IN (...)`.
- **To pull one record as JSON from the ODS database:** `SELECT TOP (1) * FROM edfi.Student WHERE StudentUSI = 4 FOR JSON PATH, WITHOUT_ARRAY_WRAPPER;`.

## Ed-Fi Sync V2 and PII obfuscation

Checked on `rel/2610.1.5` in `EdGraph.Services.DataSync.Jobs.EdFiSync`. Re-check the lines before relying on them.

- **Config:** `Obfuscation__DocumentId` and `Obfuscation__HashKeyId` are set in the Helm values of `datasync-jobs`. The document is in the `datasync-svc-obfuscations` collection. The hash key is a Key Vault secret read with `addPrefix: false`, because the worker's `SecretPrefix` is not part of that secret's name.
- **Hash:** PBKDF2-HMAC-SHA256, 1000 iterations, 16 bytes, uppercase hex. The salt is the hash key. The entropy is `{ResourceUri}:{Property}:{Value}`, with the resource as `ed-fi/students`.
- **The resource URI is part of the entropy.** The same id hashes differently under another resource, so a reference must be hashed with the resource it points to. References to students and contacts are handled that way. Other object references are copied unchanged.
- **Property lookup** matches a payload property to the first document property whose name ends with it (`EndsWith`). A short or capitalised name can match a different property than expected.
- **Identification-code remapping** runs before obfuscation, so the value that gets hashed may not be the raw `studentUniqueId`.
- **A `//` in a logged request URL** is built by the log line, not by the request.
- **To reproduce the transformation without the worker:** replay it with a synthetic key and a sample record, then compare with the destination (Step 6A.2). Keep the real key out of reports.
