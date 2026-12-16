# Flutter architecture

Constelutions has two Flutter apps: the **FincaApp Frontend** and the **Helios console**. Both use the same layers. This document describes the FincaApp Frontend. It is the reference. Private detail is in `Personal-Vault/Constelutions/Architecture/`.

## Layers

The app is **layer-first MVVM**. A folder per layer, then a folder per module.

| Folder | Layer | Content |
| --- | --- | --- |
| `lib/config/` | Setup | API client, interceptors, headers for module and project, retry |
| `lib/data/services/` | Data | Wrap the generated API client |
| `lib/data/repositories/` | Data | Wrap services. Give the UI a clean model. |
| `lib/ui/<module>/view/` | UI | Screens and widgets |
| `lib/ui/<module>/view_model/` | UI | State and actions for a screen |
| `lib/ui/core/` | UI | Shared widgets, themes and models |

```mermaid
flowchart TD
    View[view: screen and widgets] --> ViewModel[view_model: Riverpod provider]
    ViewModel --> Repository[data/repositories]
    Repository --> Service[data/services]
    Service --> Client[finca_api_client: generated, on dio]
    Client -->|HTTPS| Proxy[FincaApp Proxy]
    Config[config: interceptors, headers] -.-> Client
```

The call direction is one way: view, view model, repository, service, client. A view never calls a service.

## Rules

- **State management:** Riverpod 3 (`flutter_riverpod`).
- **Errors:** use `ApiErrorWrapper<T>` to show loading, error and data. Do not use `AsyncValue.when` directly.
- **Paged lists:** `PagedListController` holds the page state outside Riverpod. Each module has a **revision provider** that increases when data changes.
- **Navigation:** `Navigator.push`. The app does not use `go_router`. Verified in `pubspec.yaml` and by search.
- **API client:** `Frontend/finca_api_client` is generated from OpenAPI. Do not edit it by hand. `Scripts/generate-dart-client.ps1` and a CI workflow regenerate it.
- **Offline:** there is no offline mode. The device stores only the **last accessed** list.
- **File names:** `snake_case`. Code is English. Visible text is Spanish (Mexico).

## UI rules

- Mobile first. Use the brand palette and the Sora font.
- Every list has search and sort. The default sort is "Recientes". A page has 20 items.
- `RecordListToolbar` and `PagedRecordList` build lists. `EntityHeader` builds detail headers.
- The floating action button follows the FAB rule of the repository.

## Tests and design

- Maestro flows in `.maestro/` run end-to-end tests.
- Widgetbook shows widgets in isolation.
- `WebMockupV2` is a mockup with a widget registry. It maps each mockup part to a Flutter widget. Some paths in it differ from the real `ui/core/widgets` folder.

## Targets

Android, iOS, web and desktop folders exist. Fastlane workflows release Android and iOS.

## The Helios console

The Helios console is a Flutter web app in `Helios/frontend`. It uses the same layers and a generated API client.
