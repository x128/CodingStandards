# Architecture: the rules in short

Each line is a rule of [architecture.md](../architecture.md) in one sentence. Read the guide's
section when a line here is not clear, or when a review points at it. Check each line before a
commit.

### Architecture
- [ ] Three layers: Presentation -> Domain <- Data
- [ ] Domain is the stable center — depends on nothing
- [ ] Business logic lives in the domain layer (use cases and entities), not in ViewModels or
      repositories
- [ ] Repository interfaces in domain, implementations in data
- [ ] DB/API models mapped to domain models at repository boundary

### Domain
- [ ] A use case has its own input, output and rules; it is not a user action
- [ ] Use cases depend only on what the domain layer declares: entities and repository interfaces
- [ ] Use cases never depend on other use cases, ViewModels, or framework types
- [ ] Use cases are stateless (no mutable fields)
- [ ] A rule that is true of an entity whichever use case asks lives with the entity;
      application-specific rules live in use cases
- [ ] A use case whose requirements text names more than one outcome returns its own sealed type; no
      `kotlin.Result` for outcomes, no error type shared by a feature
- [ ] Code that calls a storage, network or platform library catches its exception types only
      through `storageCall` and throws `StorageException`; use cases do not catch it; no
      `runCatching` in `suspend` functions

### Presentation
- [ ] ViewModels are thin coordinators: no `if` or `when` that decides something about the subject
- [ ] ViewModels call use cases, map results to state, and catch `StorageException` — nothing more;
      a request with nothing to check and nothing to decide follows the choice recorded in the
      requirements
- [ ] One ViewModel per concern, not per screen
- [ ] UI containers are dumb layout slots — no domain awareness
- [ ] Immutable state data class
- [ ] Sealed event interface
- [ ] Unidirectional data flow (events up, state down)
- [ ] Compose screens have zero business logic

### Features
- [ ] Package by feature, layer within feature
- [ ] Koin module per feature

### Navigation
- [ ] Routes are data classes with their required parameters; no string routes
- [ ] `onBack` never empties the back stack

### DI
- [ ] All dependencies injected via constructor
- [ ] Dispatchers are injectable
- [ ] Repositories as single, use cases and ViewModels as factory
