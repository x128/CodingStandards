# Swift: the rules in short

Each line is a rule of [swift.md](../swift.md) in one sentence. Read the guide's section when a line
here is not clear, or when a review points at it. Check each line before a commit.

### Naming
- [ ] Variables describe content, not type
- [ ] Functions are verbs describing action
- [ ] Booleans have is/has/can/should prefix
- [ ] Types are PascalCase nouns
- [ ] Protocols end in -ing, -able, or describe capability

### Safety
- [ ] No force unwraps (`!`) except IBOutlets
- [ ] Guard statements for early exit
- [ ] A bug stops the program (`precondition`, `fatalError`)
- [ ] An outcome that the requirements name is returned, not thrown; when there is more than one,
      each is a case of the function's own result enum and carries the values that explain it
- [ ] Any other failure is thrown as the application's own `Error` type, with a message and the
      library's error as the cause
- [ ] `CancellationError` is passed on, never wrapped or shown as an error
- [ ] No implicitly unwrapped optionals (except IBOutlets)

### Types
- [ ] Structs for value types
- [ ] Enums for finite states
- [ ] Protocols are small and focused
- [ ] Classes only when identity/inheritance needed

### Concurrency
- [ ] async/await over callbacks
- [ ] Structured concurrency (no Task.detached for normal work)
- [ ] Actors for shared mutable state
- [ ] @MainActor for UI code

### SwiftUI
- [ ] Views are small and composable
- [ ] State flows unidirectionally
- [ ] Prefer value types
- [ ] Extract reusable components
