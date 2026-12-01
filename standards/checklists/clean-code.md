# Clean code: the rules in short

Each line is a rule of [clean-code.md](../clean-code.md) in one sentence. Read the guide's section
when a line here is not clear, or when a review points at it. Check each line before a commit.

### Naming
- [ ] Names reveal intent
- [ ] Uses domain vocabulary
- [ ] Consistent terminology
- [ ] No abbreviations — full words everywhere
- [ ] No encodings or prefixes
- [ ] Searchable (no magic numbers)

### Functions
- [ ] Does one thing; CRAP score 8 or below, or a recorded exception
- [ ] Single responsibility
- [ ] Single level of abstraction
- [ ] Few parameters (max 3)
- [ ] No side effects
- [ ] Command-query separation

### Classes
- [ ] Single responsibility
- [ ] High cohesion
- [ ] Proper encapsulation
- [ ] Composition over inheritance
- [ ] Follows SOLID principles

### Error Handling
- [ ] A bug is thrown at once and not caught in order to continue
- [ ] An outcome the requirements name is returned as a case of the result type, not thrown
- [ ] Storage, network and platform code catches the library's own exception types and throws an
      exception type the application declares, with the cause
- [ ] Only the code that started the operation catches that exception
- [ ] No swallowed exceptions
- [ ] Cancellation is passed on, never wrapped

### Testing
- [ ] Tests behavior, not implementation
- [ ] Descriptive names
- [ ] Clear AAA structure
- [ ] Independent tests
- [ ] One concept per test
