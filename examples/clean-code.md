# Examples of clean-code.md

The examples that the rules of [clean-code.md](../clean-code.md) point at, by number.

## Example 1

```
// BAD: What does this do?
d = 86400
fn(x, y)
tmp = calc()

// GOOD: Names reveal intent
secondsPerDay = 86400
calculateDistance(origin, destination)
discountedPrice = applyDiscount(originalPrice)
```

## Example 2

```
// BAD: Generic technical names
data = getData()
list = getList()
result = process(input)

// GOOD: Domain-specific vocabulary
customer = fetchCustomer(customerId)
pendingOrders = getOrdersByStatus(PENDING)
invoice = generateInvoice(order)
```

## Example 3

```
// BAD: Multiple words for same concept
fetchUser()
getCustomer()
retrieveClient()
loadAccount()

// GOOD: One word per concept
fetchUser()
fetchCustomer()
fetchClient()
fetchAccount()
```

## Example 4

```
// BAD: Abbreviated names
cfg
btn
nav
msg
doc
ctrl
mgr
repo

// GOOD: Full names
config
button
navigation
message
document
controller
manager
repository
```

## Example 5

```
// BAD: Hungarian notation, type prefixes
strName
intCount
lstUsers
IUserService
UserServiceImpl

// GOOD: Let the type system handle types
name
count
users
UserService
DatabaseUserService (an implementation of UserService, named after what makes it this one)
```

## Example 6

```
// BAD: Magic numbers and short names
if (s == 4) { ... }
for (i = 0; i < 7; i++) { ... }
t = d * 24 * 60 * 60

// GOOD: Named constants, searchable
STATUS_COMPLETE = 4
DAYS_PER_WEEK = 7

if (status == STATUS_COMPLETE) { ... }
for (day = 0; day < DAYS_PER_WEEK; day++) { ... }
totalSeconds = days * SECONDS_PER_DAY
```

## Example 7

```
// BAD: Function doing multiple things
processOrder(order) {
    // Validate order (20 lines)
    // Calculate totals (15 lines)
    // Apply discounts (20 lines)
    // Update inventory (15 lines)
    // Send confirmation (10 lines)
    // Log transaction (10 lines)
}

// GOOD: One thing per function
processOrder(order) {
    validatedOrder = validateOrder(order)
    pricedOrder = calculateTotals(validatedOrder)
    finalOrder = applyDiscounts(pricedOrder)
    updateInventory(finalOrder)
    sendConfirmation(finalOrder)
}
```

## Example 8

```
// BAD: Mixed abstraction levels
renderPage() {
    html = "<html>"
    user = database.query("SELECT * FROM users WHERE id = " + id)
    html += "<body>"
    for (field in user) {
        html += formatField(field)
    }
    response.setContentType("text/html")
    response.write(html)
}

// GOOD: Consistent abstraction
renderPage() {
    user = fetchUser(id)
    content = renderUserProfile(user)
    sendHtmlResponse(content)
}
```

## Example 9

```
// BAD: Too many parameters
createUser(name, email, age, address, city, country, phone, role, department)

// GOOD: Group related parameters
createUser(personalInfo, contactInfo, organizationInfo)

// GOOD: Or use builder pattern for many optional params
User.builder()
    .name("Alice")
    .email("alice@example.com")
    .role(ADMIN)
    .build()
```

## Example 10

```
// BAD: Hidden side effect: validatePassword() also initializes the session
validatePassword(password) {
    if (isValid(password)) {
        Session.initialize()
        return true
    }
    return false
}

// GOOD: Do what the name says, nothing more; the session has its own function
validatePassword(password) {
    return isValid(password)
}

initializeSession() {
    Session.initialize()
}
```

## Example 11

```
// BAD: Does both - modifies and returns
addAndReturnCount(item) {
    list.add(item)
    return list.size()
}

// GOOD: Separate commands from queries:
// add() is a command that changes state, count() is a query that returns data
add(item) {
    list.add(item)
}

count() {
    return list.size()
}
```

## Example 12

```
// BAD: Class doing too much
class Employee {
    calculatePay()
    saveToDatabase()
    generateReport()
    sendEmail()
    validateData()
}

// GOOD: Focused classes; Employee holds only employee data and behavior
class Employee {
    ...
}

class PayrollCalculator {
    calculatePay(employee)
}

class EmployeeRepository {
    save(employee)
}

class ReportGenerator {
    generate(employee)
}
```

## Example 13

```
// BAD: Low cohesion - unrelated methods
class Utilities {
    formatDate(date)
    calculateTax(amount)
    sendEmail(message)
    compressImage(image)
    parseJson(text)
}

// GOOD: High cohesion - related methods
class DateFormatter {
    format(date, pattern)
    parse(text, pattern)
    getRelativeTime(date)
}

class TaxCalculator {
    calculate(amount, region)
    getRate(region)
}
```

## Example 14

```
// BAD: Exposed internals
class Order {
    public items = []
    public total = 0
}

// BAD: External code manipulates directly
order.items.push(item)
order.total = order.total + item.price

// GOOD: Hidden internals, public interface
class Order {
    private items = []
    private total = 0

    addItem(item) {
        items.push(item)
        total += item.price
    }

    getTotal() {
        return total
    }
}
```

## Example 15

```
// BAD: Deep inheritance hierarchy
class Animal
class Mammal extends Animal
class Dog extends Mammal
class GermanShepherd extends Dog
class PoliceGermanShepherd extends GermanShepherd

// GOOD: Composition
class Dog {
    breed: Breed
    training: Training

    constructor(breed, training) {
        this.breed = breed
        this.training = training
    }
}

policeDog = new Dog(
    breed: GermanShepherd(),
    training: PoliceTraining()
)
```

## Example 16

```
// BAD: Multiple reasons to change: user, validation, email, persistence and reporting logic
class UserManager {
    createUser()
    validateEmail()
    sendWelcomeEmail()
    saveToDatabase()
    generateReport()
}

// GOOD: Each class has one responsibility
class UserService {
    create(userData)
}

class EmailValidator {
    validate(email)
}

class UserNotifier {
    sendWelcome(user)
}

class UserRepository {
    save(user)
}
```

## Example 17

```
// BAD: Must modify class to add new shape: each new shape adds another else-if
class AreaCalculator {
    calculate(shape) {
        if (shape.type == "circle") {
            return PI * shape.radius * shape.radius
        } else if (shape.type == "rectangle") {
            return shape.width * shape.height
        } else if (shape.type == "triangle") {
            return 0.5 * shape.base * shape.height
        }
    }
}

// GOOD: Extend without modifying: adding a new shape doesn't touch existing code
interface Shape {
    area()
}

class Circle implements Shape {
    area() { return PI * radius * radius }
}

class Rectangle implements Shape {
    area() { return width * height }
}

class Triangle implements Shape {
    area() { return 0.5 * base * height }
}

class AreaCalculator {
    calculate(shape: Shape) {
        return shape.area()
    }
}
```

## Example 18

```
// BAD: Square violates Rectangle contract:
// its setWidth() and setHeight() change both sides, which breaks expectations
class Rectangle {
    setWidth(w) { width = w }
    setHeight(h) { height = h }
    area() { return width * height }
}

class Square extends Rectangle {
    setWidth(w) { width = w; height = w }
    setHeight(h) { width = h; height = h }
}

// BAD: This assertion fails, area() returns 100
r = new Square()
r.setWidth(5)
r.setHeight(10)
assert(r.area() == 50)

// GOOD: Don't inherit if contract differs
interface Shape {
    area()
}

class Rectangle implements Shape {
    constructor(width, height)
    area() { return width * height }
}

class Square implements Shape {
    constructor(side)
    area() { return side * side }
}
```

## Example 19

```
// BAD: Fat interface
interface Worker {
    work()
    eat()
    sleep()
    attendMeeting()
    writeReport()
}

// BAD: Robot can work, but can't eat or sleep, and is forced to implement both
class Robot implements Worker {
    work() { }
    eat() { throw NotSupported }
    sleep() { throw NotSupported }
}

// GOOD: Segregated interfaces
interface Workable {
    work()
}

interface Feedable {
    eat()
}

interface Restable {
    sleep()
}

class Human implements Workable, Feedable, Restable {
    work() { }
    eat() { }
    sleep() { }
}

class Robot implements Workable {
    work() { }
}
```

## Example 20

```
// BAD: High-level depends on low-level:
// OrderService creates its concrete database and mailer itself
class OrderService {
    constructor() {
        this.database = new MySQLDatabase()
        this.mailer = new SmtpMailer()
    }
}

// GOOD: Depend on abstractions: the dependencies are injected, so a test can inject mocks
class OrderService {
    constructor(database: Database, mailer: Mailer) {
        this.database = database
        this.mailer = mailer
    }
}

orderService = new OrderService(
    new MySQLDatabase(),
    new SmtpMailer()
)

testOrderService = new OrderService(
    new MockDatabase(),
    new MockMailer()
)
```

## Example 21

```
// BAD: Duplicated logic
validateUsername(username) {
    if (username.length < 3) return "Too short"
    if (username.length > 20) return "Too long"
    if (!username.match(/^[a-zA-Z0-9]+$/)) return "Invalid characters"
    return null
}

validateDisplayName(name) {
    if (name.length < 3) return "Too short"
    if (name.length > 20) return "Too long"
    if (!name.match(/^[a-zA-Z0-9]+$/)) return "Invalid characters"
    return null
}

// GOOD: Extract common logic
validateAlphanumericField(value, fieldName, minLen = 3, maxLen = 20) {
    if (value.length < minLen) return fieldName + " too short"
    if (value.length > maxLen) return fieldName + " too long"
    if (!value.match(/^[a-zA-Z0-9]+$/)) return fieldName + " has invalid characters"
    return null
}

validateUsername(username) {
    return validateAlphanumericField(username, "Username")
}

validateDisplayName(name) {
    return validateAlphanumericField(name, "Display name")
}
```

## Example 22

```
// BAD: Over-engineered
class StringReverserFactory {
    createReverser(type) {
        switch(type) {
            case "recursive": return new RecursiveReverser()
            case "iterative": return new IterativeReverser()
            case "functional": return new FunctionalReverser()
        }
    }
}

class RecursiveReverser implements StringReverser {
    reverse(str) {
        if (str.length <= 1) return str
        return reverse(str.substring(1)) + str[0]
    }
}

// GOOD: Simple solution
reverse(str) {
    return str.split('').reverse().join('')
}
```

## Example 23

```
// BAD: Building for imaginary future:
// a cache "we might need", a load balancer "for scale", plugins "for extensibility"
class UserService {
    constructor() {
        this.cache = new DistributedCache()
        this.loadBalancer = new LoadBalancer()
        this.plugins = new PluginSystem()
    }
}

// GOOD: Build what you need now; add caching when you need it, not before
class UserService {
    constructor(repository) {
        this.repository = repository
    }

    getUser(id) {
        return repository.find(id)
    }
}
```

## Example 24

```
// BAD: comments repeat what the code says
// Increment counter by one
counter = counter + 1

// Loop through all users
for (user in users) {
    // Check if user is active
    if (user.isActive) {
        // Add to active list
        activeUsers.add(user)
    }
}

// GOOD: the code says it itself
counter++

activeUsers = users.filter(user => user.isActive)

// BAD: comments give a unit and a reason, say what the code does, and keep dead code
// Timeout in seconds. iOS ends a background task after 30 s and terminates the app
t = 30

// Skip files that are too big to upload.
// file.size is 0 for files over 2 GB (library issue #412), so read the size from disk
if (fileSystem.sizeOf(file.path) > 5000000) {
    return
}
// size = file.size

// GOOD: names say what the code does and where it leaves the obvious way;
// each reason is a test that fails if the code goes the obvious way
IOS_BACKGROUND_TASK_LIMIT_SECONDS = 30
MAX_UPLOAD_BYTES = 5000000

if (isTooBigToUpload(file)) {
    return
}

isTooBigToUpload(file) {
    return fileSystem.sizeOf(file.path) > MAX_UPLOAD_BYTES
}

test(
    "a background task ends within the 30 s that iOS gives it; after that iOS terminates the app"
) { ... }
test(
    "a file over 2 GB is too big to upload, " +
    "although the library gives its size as 0 (library issue #412)"
) { ... }

// BAD: the comments describe the condition, and give the business rule and its source
// Check if user is admin
// Only admins can access financial reports (SOX compliance)
if (user.role == "admin") { }

// GOOD: the name says the rule and the law it comes from; its test names the source too
if (canSeeFinancialReportsUnderSox(user)) { }

canSeeFinancialReportsUnderSox(user) {
    return user.role == ADMIN
}

test("only an admin can see financial reports, as SOX compliance requires") { ... }

// BAD: the documentation comment holds the contract of the function
/**
 * Exports project to specified format.
 * @param project - Project to export. Must have at least one track.
 * @param options.format - Output format (mp4, mov, webm)
 * @param options.quality - Quality preset (low, medium, high)
 * @returns Promise resolving to exported file path
 * @throws InvalidProjectError if project has no tracks
 * @throws InsufficientStorageError if disk space < estimated output size
 */
export(project, options)

// GOOD: the types hold the contract, and the compiler checks it
ExportFormat = MP4 | MOV | WEBM
ExportQuality = LOW | MEDIUM | HIGH
ExportResult = Exported(file) | ProjectHasNoTracks | NotEnoughStorage(estimatedBytes, freeBytes)

async exportProject(project, format: ExportFormat, quality: ExportQuality): ExportResult

// BAD: the comment points to the specification
// RFC 9110, section 14.4
header = "bytes " + first + "-" + last + "/" + total

// GOOD: the name of the function and of its test point to it
header = rfc9110ContentRangeHeader(first, last, total)

test("the Content-Range header is written as RFC 9110, section 14.4 defines it") { ... }
```

## Example 25

```
// BAD: Continue with bad state:
// missing data is "fixed" with defaults and the function goes on with questionable data
processOrder(order) {
    if (order == null) {
        order = new Order()
    }
    if (order.items == null) {
        order.items = []
    }
    ...
}

// GOOD: A bug is thrown at once; an outcome the requirements name is returned;
// after the checks the function can trust the order
processOrder(order): ProcessOrderResult {
    if (order == null) throw InvalidArgumentError("Order required")
    if (order.items == null) throw InvalidStateError("Order has no items")
    if (order.items.isEmpty()) return ProcessOrderResult.EmptyOrder

    ...
}
```

## Example 26

```
// BAD: Catches everything and throws a generic exception without the cause,
// so nobody can tell what went wrong
save(user) {
    try {
        database.insert(user)
    } catch (e) {
        throw new Error("Save failed")
    }
}

// GOOD: The library's own types are caught; an outcome the requirements name is returned
save(user): SaveUserResult {
    try {
        database.insert(user)
        return SaveUserResult.Saved
    } catch (DuplicateKeyException e) {
        return SaveUserResult.EmailAlreadyUsed
    } catch (ConnectionException e) {
        throw new StorageException("Cannot save user", e)
    } catch (ValidationException e) {
        return SaveUserResult.InvalidUserData(e.violations)
    }
}
```

## Example 27

```
// BAD: Silent failure: the error is lost and an empty config is returned
loadConfig() {
    try {
        return parseConfigFile()
    } catch (e) {
        return {}
    }
}

// GOOD: Handle meaningfully or propagate
loadConfig() {
    try {
        return parseConfigFile()
    } catch (FileNotFoundException e) {
        log.info("No config file, using defaults")
        return defaultConfig()
    } catch (ParseException e) {
        throw new ConfigurationError("Invalid config syntax", e)
    }
}
```

## Example 28

```
// BAD: An outcome the requirements name is thrown
getUser(id) {
    user = userRepository.find(id)
    if (user == null) throw UserNotFoundException(id)
    return user
}

// GOOD: The outcome is a case of the function's result type;
// the code that started the operation handles every case
// and is the one place that catches StorageException
getUser(id): GetUserResult {
    user = userRepository.find(id)
    if (user == null) return GetUserResult.UserNotFound(id)
    return GetUserResult.Found(user)
}

showUser(id) {
    catchingStorageFailure(onFailure = showGeneralError) {
        match getUser(id) {
            Found(user) => display(user)
            UserNotFound(id) => showUserNotFound(id)
        }
    }
}

catchingStorageFailure(onFailure, operation) {
    try {
        operation()
    } catch (StorageException e) {
        onFailure()
    }
}
```

## Example 29

```
// BAD: Tests implementation details: it reads the private state _items
test("adds item to internal array") {
    cart = new ShoppingCart()
    cart.add(item)
    assert(cart._items.length == 1)
    assert(cart._items[0] == item)
}

// GOOD: Tests behavior
test("added item appears in cart") {
    // Arrange
    cart = new ShoppingCart()

    // Act
    cart.add(item)

    // Assert
    assert(cart.contains(item))
    assert(cart.itemCount() == 1)
}
```

## Example 30

```
// BAD: Vague names
test_add()
test_user()
test_1()

// GOOD: Describes scenario and expectation
test_add_increasesItemCount_whenCartIsEmpty()
test_add_returnsOutOfStock_whenItemOutOfStock()
test_checkout_appliesDiscount_whenCouponIsValid()
```

## Example 31

```
// BAD: Mixed concerns
test_order_processing() {
    order = createOrder()
    result = process(order)
    assert(result.success)
    order2 = createAnotherOrder()
    result2 = process(order2)
    assert(result2.total == 100)
}

// GOOD: Clear AAA structure
test_process_returnsSuccess_forValidOrder() {
    // Arrange
    order = OrderBuilder()
        .withItem(product, quantity: 2)
        .withShipping(standard)
        .build()

    // Act
    result = processor.process(order)

    // Assert
    assert(result.isSuccess)
}
```

## Example 32

```
// BAD: Multiple unrelated assertions: the audit log and the welcome email are different concerns
test_user_creation() {
    user = createUser(data)
    assert(user.name == "Alice")
    assert(user.email == "alice@example.com")
    assert(user.createdAt != null)
    assert(auditLog.contains("user created"))
    assert(welcomeEmail.wasSent())
}

// GOOD: Separate tests for separate behaviors
test_createUser_setsNameFromInput() {
    // Act
    user = createUser(name: "Alice")

    // Assert
    assert(user.name == "Alice")
}

test_createUser_logsToAuditTrail() {
    // Act
    createUser(data)

    // Assert
    assert(auditLog.contains("user created"))
}

test_createUser_sendsWelcomeEmail() {
    // Act
    createUser(data)

    // Assert
    assert(welcomeEmail.wasSent())
}
```

## Example 33

```
// BAD: Tests depend on each other: test_update_user needs the user that test_create_user made
sharedUser = null

test_create_user() {
    sharedUser = createUser()
    assert(sharedUser != null)
}

test_update_user() {
    sharedUser.name = "New Name"
    save(sharedUser)
    assert(sharedUser.name == "New Name")
}

// GOOD: Each test is self-contained: it creates its own test data
test_update_changesUserName() {
    // Arrange
    user = createUser(name: "Old Name")

    // Act
    user.name = "New Name"
    save(user)

    // Assert
    assert(user.name == "New Name")
}
```
