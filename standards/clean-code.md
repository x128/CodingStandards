# Clean Code Principles

Language-agnostic principles for writing maintainable, readable, and robust code.

## Table of Contents
1. [Naming](#naming)
2. [Functions](#functions)
3. [Classes & Modules](#classes--modules)
4. [SOLID Principles](#solid-principles)
5. [DRY & KISS](#dry--kiss)
6. [Comments](#comments)
7. [Error Handling](#error-handling)
8. [Testing](#testing)
9. [Code Smells](#code-smells)

---

## Naming

### Intention-Revealing Names

(example 1 in [examples/clean-code.md](examples/clean-code.md))

### Use Domain Language

(example 2 in [examples/clean-code.md](examples/clean-code.md))

### Consistent Vocabulary

(example 3 in [examples/clean-code.md](examples/clean-code.md))

### No Abbreviations

Use full words in all identifiers — classes, functions, variables, modules,
packages, file names, document titles. If a concept has a recognized full
name, spell it out.

(example 4 in [examples/clean-code.md](examples/clean-code.md))

Abbreviations that are industry-standard terms in their own right are fine:
`URL`, `HTTP`, `JSON`, `PDF`, `HTML`, `API`, `ID`, `iOS`. The test: would
a colleague type the full expansion in conversation? Nobody says "Uniform
Resource Locator" — so `URL` is the real name, not an abbreviation.

### Avoid Encodings

(example 5 in [examples/clean-code.md](examples/clean-code.md))

### Searchable Names

(example 6 in [examples/clean-code.md](examples/clean-code.md))

---

## Functions

### One Thing per Function

A function does one thing: each step in it is one level of abstraction below its name. A part that
can get a name which does not just restate its code becomes a function with that name. A function
whose body says no more than its name is put back where it is called; a use case under the second
answer to "A request with nothing to check or decide" stays (architecture.md, "A request with no
rules"). Size is not counted in lines, for functions, classes, files or tests.

**CRAP score.** Each function is measured by its CRAP score: complexity² × (1 − coverage)³ +
complexity. Complexity is the number of decisions in the function plus one. Coverage is the share of
the function that the project's automated tests run, from 0 to 1. The score is 8 or below: a fully
tested function may have up to 8 paths, an untested one two. Above 8 the function is split into
named parts or covered by tests. A function that reads better whole, such as one `when` over the
options of a command line or a flat list of checks in the order of the rules, each returning its
refusal, may stay above 8; it is not wrapped in a helper type only to lower the score, and the
exception is recorded in `AGENTS.md`, "How the code is made". (The formula is Savoia's and Evans'
crap4j; 8 is the limit at which R. C. Martin's crap4java fails a build. crap4j's own limit of 30 was
set for old, untested code.)

(example 7 in [examples/clean-code.md](examples/clean-code.md))

### Single Level of Abstraction

(example 8 in [examples/clean-code.md](examples/clean-code.md))

### Minimal Parameters

(example 9 in [examples/clean-code.md](examples/clean-code.md))

### No Side Effects

(example 10 in [examples/clean-code.md](examples/clean-code.md))

### Command-Query Separation

(example 11 in [examples/clean-code.md](examples/clean-code.md))

---

## Classes & Modules

### Single Responsibility

(example 12 in [examples/clean-code.md](examples/clean-code.md))

### Cohesion

(example 13 in [examples/clean-code.md](examples/clean-code.md))

### Encapsulation

(example 14 in [examples/clean-code.md](examples/clean-code.md))

### Composition Over Inheritance

(example 15 in [examples/clean-code.md](examples/clean-code.md))

---

## SOLID Principles

### Single Responsibility Principle (SRP)

A class should have only one reason to change.

(example 16 in [examples/clean-code.md](examples/clean-code.md))

### Open/Closed Principle (OCP)

Open for extension, closed for modification.

(example 17 in [examples/clean-code.md](examples/clean-code.md))

### Liskov Substitution Principle (LSP)

Subtypes must be substitutable for their base types.

(example 18 in [examples/clean-code.md](examples/clean-code.md))

### Interface Segregation Principle (ISP)

Clients shouldn't depend on interfaces they don't use.

(example 19 in [examples/clean-code.md](examples/clean-code.md))

### Dependency Inversion Principle (DIP)

Depend on abstractions, not concretions.

(example 20 in [examples/clean-code.md](examples/clean-code.md))

---

## DRY & KISS

### DRY (Don't Repeat Yourself)

(example 21 in [examples/clean-code.md](examples/clean-code.md))

### KISS (Keep It Simple, Stupid)

(example 22 in [examples/clean-code.md](examples/clean-code.md))

### YAGNI (You Aren't Gonna Need It)

(example 23 in [examples/clean-code.md](examples/clean-code.md))

---

## Comments

Code has no comments. What you want to write in a comment becomes code that says it:

| The comment would say | Write instead |
|---|---|
| what the next line already says | nothing more: write the line plainly, `counter++` or `users.filter(user => user.isActive)`; the line itself says it |
| what a block of code does | a function named after what the block is for |
| what a function is for | a better name for the function |
| what a value means, or its unit | a name, a named constant or a type |
| what must be true here | a type that allows nothing else, or a check that fails: `require`, `check`, an assertion |
| why the obvious way is not used, or a warning | a name at that place in the code that says it, and a test whose name gives the whole reason and that fails when the code is changed the obvious way |
| which outside specification, law or algorithm the code follows | the name of the function, and of its test |
| which rule of the project's requirements the code follows | the name of its test; the name in the code says the rule in words |
| what a function promises: what it does with a row that is missing, what it never throws | the name of the function, such as `deleteIfPresent`, a type for each outcome, and a test |
| work still to do | a task in the tracker |
| who changed what, what was tried | the commit message |
| old code that might come back | the commit message that deletes it, saying what it did; the history keeps the code |

Tests follow the same rule, with one fixed exception: every test marks its parts with
`// Arrange`, `// Act`, `// Assert` or with `// Given`, `// When`, `// Then`, in capitals or in
lower case. A project keeps to one set. Everything else a test has to say goes into its name, its
helpers and its assertions.

**A comment is never just deleted.** What an existing comment says first moves where the table says.
A reason, a warning, a unit, an outside source or a promise goes into the code where its reader
looks — a name, a type, a check — and a test pins it; a test, a plan or a tracker alone is not where
the reader of the code looks. Only work still to do goes to the tracker, and only history to the
commit message. Only then does the comment go. If nothing in the table carries it, the comment stays
until something does. Information is not lost.

**Where there is no comment, the same holds.** A reason, a warning, a unit, an outside source or a
promise that only a test name, the requirements or the tracker gives gets a name in the code it
explains, as the table shows.

**A project may allow comments.** Its answer to "Comments in the code" is the choice: (a) code
without comments, or (b) comments the writer writes and updates where it sees fit. Under (a), a
kind a project needs, such as reference documentation of a library that other teams use, is added to
it when it comes up, with where it goes; only those kinds are written, and only there.

**The lint step checks it.** Under (a), the project's lint step fails when the source holds a
comment other than the test markers and the kinds that the answer allows
(`templates/review/project/gates.sh` has the commands). A license header that the project's license
requires is not a comment to a reader, and neither is a directive that a tool reads from a comment,
such as `// swiftlint:disable:next`; a directive is used only where an annotation cannot do the
same.

(example 24 in [examples/clean-code.md](examples/clean-code.md))

---

## Error Handling

### Fail Fast

(example 25 in [examples/clean-code.md](examples/clean-code.md))

### Use Specific Exceptions

This is for the code that touches the storage, network or platform. It catches the library's own
exception types, never everything, and throws an exception type that the application declares, with
the original as the cause.

(example 26 in [examples/clean-code.md](examples/clean-code.md))

### Don't Swallow Exceptions

(example 27 in [examples/clean-code.md](examples/clean-code.md))

### Report a Failure by Its Kind

A function reports a failure according to its kind.

- A bug: a broken precondition or invariant. It is thrown as an exception. No code catches it in
  order to continue. Only the top-level handler catches it, to log it and stop the operation.
- An outcome that the requirements name, such as "book not found" or "no connection". It is returned
  as a case of the function's result type. The signature names it and the caller must handle it.
- Any other failure of storage, network or the platform. The code that touches the storage, network
  or platform throws it as an exception type that the application declares, with the library's
  exception kept as the cause. It wraps only the library's own failure types, never everything. Each
  side writes its catch once: the code that touches a library catches through one function, and the
  code that starts operations catches through one function. One place catches it: the code that
  started the operation. It tells the user and abandons or retries the operation. Code in between
  does not catch it in order to continue; it may clean up and rethrow.

Cancellation is not a failure. It is passed on as it is: never wrapped, never shown to the user as
an error.

(example 28 in [examples/clean-code.md](examples/clean-code.md))

---

## Testing

### Test Behavior, Not Implementation

(example 29 in [examples/clean-code.md](examples/clean-code.md))

### Descriptive Test Names

(example 30 in [examples/clean-code.md](examples/clean-code.md))

### Arrange-Act-Assert

(example 31 in [examples/clean-code.md](examples/clean-code.md))

### One Assertion Per Test (Conceptually)

(example 32 in [examples/clean-code.md](examples/clean-code.md))

### Test Independence

(example 33 in [examples/clean-code.md](examples/clean-code.md))

---

## Code Smells

### Long Function
**Smell:** Does more than one thing: parts of it could get names of their own, or its CRAP score is
above 8 without a recorded exception **Fix:** Extract the parts as functions named after what they
do, or cover the function with tests; a function that reads better whole keeps its form and its
exception is recorded ("One Thing per Function")

### Large Class
**Smell:** More than one responsibility: more than one reason to change, a vague name such as
`Manager` or `Processor`, fields that only some of its functions use **Fix:** Split into focused
classes. Never split by line count

### Long Parameter List
**Smell:** More than 3 parameters
**Fix:** Introduce parameter object or builder

### Duplicate Code
**Smell:** Same code in multiple places
**Fix:** Extract to shared function/class

### Feature Envy
**Smell:** Method uses another class's data more than its own
**Fix:** Move method to the class it envies

### Data Clumps
**Smell:** Same group of data appears together repeatedly
**Fix:** Extract into a class

### Primitive Obsession
**Smell:** Using primitives instead of small objects
**Fix:** Create value objects (Money, Email, PhoneNumber)

### Switch Statements
**Smell:** Same switch on type in multiple places
**Fix:** Replace with polymorphism

### Parallel Inheritance
**Smell:** Creating subclass in one hierarchy requires subclass in another
**Fix:** Merge hierarchies or use composition

### Lazy Class
**Smell:** Class that doesn't do enough
**Fix:** Merge with another class

### Speculative Generality
**Smell:** "We might need this someday"
**Fix:** Remove until actually needed

### Dead Code
**Smell:** Unreachable or unused code
**Fix:** Delete it

---

## Summary Checklist

The rules in short: [checklists/clean-code.md](checklists/clean-code.md).

