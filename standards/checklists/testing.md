# Testing: the rules in short

Each line is a rule of [testing.md](../testing.md) in one sentence. Read the guide's section when a
line here is not clear, or when a review points at it. Check each line before a commit.

### Structure
- [ ] Every test follows AAA (Arrange-Act-Assert, or Given-When-Then)
- [ ] One concept per test
- [ ] Tests are independent (no shared mutable state)
- [ ] Test names follow action → [condition] → result pattern
- [ ] Kotlin: backtick-quoted descriptive names; underscores in Android device tests below `minSdk`
      30
- [ ] Swift: `test_action[_condition]_result` format

### Coverage
- [ ] Every feature has unit, integration, and end-to-end tests
- [ ] Every platform has end-to-end tests
- [ ] Multiple scenarios per level (not just one test per component)

### Strategy
- [ ] Domain layer: unit tests with fakes
- [ ] Data layer: integration tests with in-memory DB
- [ ] Presentation layer: ViewModel tests with Turbine
- [ ] Fakes preferred over mocking frameworks

### UI Tests
- [ ] One test class per app flow/concept
- [ ] Class naming: `{Flow}UITests`
- [ ] Shared navigation in private helper methods

### Quality
- [ ] A new test is seen failing once: break the code it covers, run it, put the code back
- [ ] Tests document behavior (readable as specs)
- [ ] Test data uses factory functions with defaults
- [ ] No test waits a fixed time for work to finish
- [ ] No tests for trivial/generated code

### Shared Resources & External Dependencies
- [ ] Expensive shared resources use thread-safe lazy init with `@AfterClass` cleanup
- [ ] Tests requiring optional files use `assumeTrue` (skip, not fail)
- [ ] Resource discovery extracted into shared helpers
- [ ] Missing resource messages tell developers how to obtain them
