# Intermediate micro pack: review digest

Generated on 2026-12-21 from the problem files in this folder, for sign-off before anything is seeded beyond a
local machine. The JSON files are authoritative; this page only makes them readable. Source textbook: EconGraphs,
*Intermediate Microeconomics* (consumer theory, chapters 4 to 9), in the book's notation.

How to read a problem: **Graded** items are what a student must teach to earn credit (equations, conditions,
simplifications and steps). **Context** items (definitions) are recognized but carry no credit. Every graded
condition is something the problem text asks for or states, and where a problem grades a method the text names that method.
Symbols are written without subscripts (`x1` is x₁, `p2` is p₂); the Lagrange multiplier λ is written `lam`.
Effects of a price change and the slope of the budget line are signed, and each problem says so.

| # | Concept | Textbook sections | Intro | Standard | Hard |
|---|---|---|---|---|---|
| 1 | [Marginal rate of substitution](#1-marginal-rate-of-substitution) | 4.2, 4.3, 4.7, 4.11, 4.13 | `MRS = 3` | `MRS = 6` | `x1 = 16` |
| 2 | [Budget line](#2-budget-line) | 7.3, 7.4 | `slopeBL = -2` | `x2 = 10` | `dm = 20` |
| 3 | [Tangency condition](#3-tangency-condition) | 5.3, 7.5, 7.6 | `x1 = 10` | `x2 = 20` | `x2 = 20` |
| 4 | [Lagrange method for utility maximization](#4-lagrange-method-for-utility-maximization) | 5.4, 7.7 | `x1 = 20` | `lam = 2` | `x2 = 10` |
| 5 | [Cobb-Douglas demand](#5-cobb-douglas-demand) | 4.11, 8.2 | `x1 = 15` | `x2 = 20` | `b = 2` |
| 6 | [Perfect substitutes and perfect complements](#6-perfect-substitutes-and-perfect-complements) | 4.9, 4.10, 6.1, 6.2, 8.3, 8.4 | `x1 = 20` | `x1 = 10` | `p1 = 6` |
| 7 | [Quasilinear demand](#7-quasilinear-demand) | 4.13, 8.5 | `x1 = 5` | `x2 = 70` | `x1 = 15` |
| 8 | [Income and substitution effects (Hicks decomposition)](#8-income-and-substitution-effects-hicks-decomposition) | 9.1, 9.2, 9.3, 9.7 | `TE = -18` | `x1B = 16` | `IE = -4` |

## 1. Marginal rate of substitution

Folder `concepts/marginal_rate_of_substitution/` · textbook sections 4.2, 4.3, 4.7, 4.11, 4.13

Symbols: `x1` (quantity of good 1), `x2` (quantity of good 2), `u` (utility), `MU1` (marginal utility of good 1), `MU2` (marginal utility of good 2), `MRS` (marginal rate of substitution (MU1/MU2)), `a` (utility-function parameter on good 1), `b` (utility-function parameter on good 2).

### 1.1 Intro: `mrs_product_utility_at_bundle`

> Chuck's preferences over fish (good 1) and coconuts (good 2) are represented by the utility function u(x1, x2) = x1*x2. He currently has the bundle x1 = 4 and x2 = 12. Starting from the two marginal utilities, find his marginal rate of substitution at this bundle and say in words what it means. Would his MRS be the same at a different bundle on the same indifference curve?

**Answer:** `MRS = 3` · 8 graded items · given values `x1 = 4`, `x2 = 12`

- Context, definition of *marginal rate of substitution*: the amount of good 2 the consumer is willing to give up to get one more unit of good 1; it is the magnitude of the slope of the indifference curve through the bundle.
- Graded equation, Marginal utility of good 1 for u = x1*x2: `MU1 = x2`
- Graded equation, Marginal utility of good 2 for u = x1*x2: `MU2 = x1`
- Graded equation, MRS as the ratio of marginal utilities: `MRS = MU1/MU2`
- Graded equation, MRS formula for u = x1*x2: `MRS = x2/x1`
- Graded condition, The rate of substitution is evaluated at a specific bundle: the marginal rate of substitution depends on the bundle, so it must be evaluated at the quantities the consumer currently holds; at a different bundle on the same indifference curve it takes a different value.
- Graded equation, Final answer for the MRS at the bundle: `MRS = 3`
- Graded step 1, Differentiate the utility function: take the partial derivative of u = x1*x2 with respect to each good: MU1 = x2 and MU2 = x1. *Why:* the MRS is built from the two marginal utilities.
- Graded step 2, Form MU1/MU2 and plug in the bundle: divide MU1 by MU2 to get MRS = x2/x1, then substitute x1 = 4 and x2 = 12 to get MRS = 3: Chuck would give up 3 coconuts for one more fish. *Why:* turn the general ratio into the rate of exchange at Chuck's current bundle.

### 1.2 Standard: `mrs_cobb_douglas_exponents`

> A consumer has the Cobb-Douglas utility function u(x1, x2) = x1^a * x2^b Starting from the two marginal utilities, derive the marginal rate of substitution in terms of a, b, x1 and x2. Then evaluate it for a = 2 and b = 1 at the bundle x1 = 3, x2 = 9. Is the MRS the same at every bundle on an indifference curve? Explain.

**Answer:** `MRS = 6` · 10 graded items · given values `a = 2`, `b = 1`, `x1 = 3`, `x2 = 9`

- Context, definition of *marginal rate of substitution*: the amount of good 2 the consumer is willing to give up to get one more unit of good 1; it is the magnitude of the slope of the indifference curve through the bundle.
- Graded equation, Marginal utility of good 1 for Cobb-Douglas utility: `MU1 = a*x1**(a - 1)*x2**b`
- Graded equation, Marginal utility of good 2 for Cobb-Douglas utility: `MU2 = b*x1**a*x2**(b - 1)`
- Graded equation, MRS as the ratio of marginal utilities: `MRS = MU1/MU2`
- Graded simplification, Common powers cancel in the ratio: both marginal utilities share powers of the two quantities, so dividing one by the other removes them. *Result:* the shared powers divide out and what remains is the exponent ratio times the quantity ratio, good two over good one.
- Graded equation, Cobb-Douglas MRS formula: `MRS = a*x2/(b*x1)`
- Graded condition, The rate of substitution is evaluated at a specific bundle: the marginal rate of substitution depends on the bundle, so it must be evaluated at the quantities the consumer currently holds; at a different bundle on the same indifference curve it takes a different value.
- Graded equation, Final answer for the MRS at the bundle: `MRS = 6`
- Graded step 1, Differentiate the utility function: use the power rule on u = x1^a * x2^b: MU1 = a*x1^(a-1)*x2^b and MU2 = b*x1^a*x2^(b-1). *Why:* the MRS is built from the two marginal utilities.
- Graded step 2, Divide and cancel: divide MU1 by MU2 and cancel the common powers to get MRS = (a*x2)/(b*x1). *Why:* a simplified formula shows the MRS depends only on the ratio of the two quantities.
- Graded step 3, Plug in the exponents and the bundle: substitute a = 2, b = 1, x1 = 3 and x2 = 9 into (a*x2)/(b*x1) to get MRS = 18/3 = 6. *Why:* get the rate of exchange at this particular bundle.

### 1.3 Hard: `mrs_quasilinear_find_quantity`

> A consumer's preferences are represented by the quasilinear utility function u(x1, x2) = 4*sqrt(x1) + x2. At her current bundle her marginal rate of substitution is 1/2: at the margin she would give up good 2 for good 1 at a rate of half a unit of good 2 per unit of good 1. Starting from the two marginal utilities, work out how many units of good 1 she has. Explain why the amount of good 2 she holds does not matter, and why only one quantity of good 1 is consistent with this MRS.

**Answer:** `x1 = 16` · 9 graded items · given values `MRS = 0.5`

- Context, definition of *marginal rate of substitution*: the amount of good 2 the consumer is willing to give up to get one more unit of good 1; it is the magnitude of the slope of the indifference curve through the bundle.
- Graded equation, Marginal utility of good 1 for u = 4*sqrt(x1) + x2: `MU1 = 2/sqrt(x1)`
- Graded equation, Marginal utility of good 2 for u = 4*sqrt(x1) + x2: `MU2 = 1`
- Graded equation, MRS as the ratio of marginal utilities: `MRS = MU1/MU2`
- Graded condition, With quasilinear utility the rate depends only on good 1: utility is linear in good two, so its marginal utility is the same at every bundle and the marginal rate of substitution depends only on the quantity of good one; the indifference curves are vertical shifts of each other.
- Graded condition, Diminishing marginal rate of substitution: the marginal rate of substitution falls as the quantity of good one rises, so each value of the rate corresponds to exactly one quantity of good one.
- Graded equation, Final answer for the quantity of good 1: `x1 = 16`
- Graded step 1, Differentiate the utility function: differentiate u = 4*sqrt(x1) + x2: MU1 = 2/sqrt(x1) and MU2 = 1. *Why:* the MRS is built from the two marginal utilities.
- Graded step 2, Set the MRS formula equal to the stated rate: write MRS = MU1/MU2 = 2/sqrt(x1) and set it equal to the stated rate, 1/2. *Why:* the stated rate of exchange is the MRS at her bundle, which pins down x1.
- Graded step 3, Solve for the quantity of good 1: solve 2/sqrt(x1) = 1/2: sqrt(x1) = 4, so x1 = 16. *Why:* recover the quantity of good 1 that matches the stated MRS.

**Misconceptions Apollo watches for in this concept**

- *Inverts the MRS ratio.* Writes the MRS as MU2/MU1 (for u = x1*x2, x1/x2 instead of x2/x1). With good 1 on the horizontal axis the MRS is MU1/MU2: the amount of good 2 the consumer would give up for one more unit of good 1.
- *Treats the MRS as one number for the whole curve.* Believes a utility function has a single MRS. For most preferences the MRS depends on the bundle and changes as the consumer moves along an indifference curve.
- *Confuses the MRS with the utility level.* Plugs the bundle into the utility function and reports that number as the MRS. The MRS is a ratio of marginal utilities (a rate of exchange between the goods), not a level of utility.

## 2. Budget line

Folder `concepts/budget_line/` · textbook sections 7.3, 7.4

Symbols: `x1` (quantity of good 1), `x2` (quantity of good 2), `p1` (price of good 1), `p2` (price of good 2), `m` (income), `x1bar` (horizontal intercept of the budget line (m/p1)), `x2bar` (vertical intercept of the budget line (m/p2)), `slopeBL` (slope of the budget line (-p1/p2)), `p1new` (price of good 1 after the price change), `mnew` (income needed to afford the original bundle at the new price), `dm` (change in income).

### 2.1 Intro: `budget_intercepts_and_slope`

> Jordan has m = 60 dollars to spend on apples (good 1) and bananas (good 2). Apples cost p1 = 6 dollars each and bananas cost p2 = 3 dollars each. Write her budget line, find both of its intercepts (apples on the horizontal axis), and use the intercepts to find the slope of the budget line, including its sign. Explain why her income does not affect the slope, and say what the slope tells her.

**Answer:** `slopeBL = -2` · 9 graded items · given values `m = 60`, `p1 = 6`, `p2 = 3`

- Context, definition of *budget line*: the bundles that cost exactly the consumer's income, p1*x1 + p2*x2 = m, so every dollar is spent on one of the two goods.
- Graded equation, Horizontal intercept (all income on good 1): `p1*x1bar = m`
- Graded equation, Vertical intercept (all income on good 2): `p2*x2bar = m`
- Graded equation, Slope as rise over run between the intercepts: `slopeBL = -x2bar/x1bar`
- Graded simplification, Income cancels, leaving the price ratio: the two intercepts are income divided by each price, so income appears in both the rise and the run. *Result:* income divides out of the ratio of intercepts and the slope is minus the price ratio, the price of good one over the price of good two.
- Graded condition, The price ratio (the slope's magnitude) is the opportunity cost of good 1: the price ratio, which is the magnitude of the slope of the budget line, is how many units of good two must be given up to buy one more unit of good one, whatever the level of income.
- Graded equation, Final answer for the slope: `slopeBL = -2`
- Graded step 1, Write the budget line: write spending on apples plus spending on bananas equal to income: 6*x1 + 3*x2 = 60. *Why:* the budget line is the starting point for the intercepts and the slope.
- Graded step 2, Find the two intercepts: set x2 = 0 to get x1bar = 60/6 = 10 apples, and set x1 = 0 to get x2bar = 60/3 = 20 bananas. *Why:* the intercepts are the most of each good she could buy and pin down the line.
- Graded step 3, Compute the slope and interpret it: take minus the vertical intercept over the horizontal intercept: -20/10 = -2, which is -p1/p2, so one more apple costs her 2 bananas. *Why:* the slope is the market rate of exchange between the two goods.

### 2.2 Standard: `budget_remaining_good_two`

> Jordan has m = 90 dollars. Good 1 costs p1 = 6 dollars per unit and good 2 costs p2 = 3 dollars per unit. She decides to buy x1 = 10 units of good 1 and spend everything that is left on good 2. How many units of good 2 does she buy? If she bought one more unit of good 1 instead, how many units of good 2 would she have to give up, and how does that number relate to the slope of her budget line?

**Answer:** `x2 = 10` · 7 graded items · given values `m = 90`, `p1 = 6`, `p2 = 3`, `x1 = 10`

- Context, definition of *budget line*: the bundles that cost exactly the consumer's income, p1*x1 + p2*x2 = m, so every dollar is spent on one of the two goods.
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, All income is spent: she spends everything that is left on good two, so the bundle lies on the budget line and not inside the budget set.
- Graded condition, The price ratio (the slope's magnitude) is the opportunity cost of good 1: the price ratio, which is the magnitude of the slope of the budget line, is how many units of good two must be given up to buy one more unit of good one, whatever the level of income.
- Graded equation, Final answer for the quantity of good 2: `x2 = 10`
- Graded step 1, Compute spending on good 1: multiply the price of good 1 by the quantity bought: 6*10 = 60 dollars. *Why:* find how much of her income is already committed.
- Graded step 2, Spend the rest on good 2: subtract from income to get 90 - 60 = 30 dollars left, then divide by p2 = 3 to get x2 = 10. *Why:* the leftover income divided by the price gives the quantity on the budget line.
- Graded step 3, State the trade-off: one more unit of good 1 costs 6 dollars, which is p1/p2 = 2 units of good 2, so she would have to give up 2 units of good 2. *Why:* the price ratio is the opportunity cost of good 1 along the budget line.

### 2.3 Hard: `budget_compensating_income`

> Jordan has m = 80 dollars and faces prices p1 = 4 and p2 = 2. She buys the bundle x1 = 10, x2 = 20, which uses up all her income. The price of good 1 then rises to 6 dollars. Work out what her original bundle costs at the new price, and from that how much extra income she would need so that the bundle is exactly affordable again. Describe what happens to her budget line at each stage.

**Answer:** `dm = 20` · 7 graded items · given values `m = 80`, `p1 = 4`, `p2 = 2`, `p1new = 6`, `x1 = 10`, `x2 = 20`

- Graded equation, Budget line through the original bundle at the new price: `p1new*x1 + p2*x2 = mnew`
- Graded equation, Extra income needed: `dm = mnew - m`
- Graded condition, A price rise pivots the budget line inward: when the price of good one rises the horizontal intercept moves left while the vertical intercept stays put, so the line becomes steeper and the original bundle is no longer affordable.
- Graded condition, An income rise is a parallel shift: extra income moves both intercepts out in proportion without changing the price ratio, so the new line is parallel to the steeper line and passes through the original bundle.
- Graded equation, Final answer for the extra income: `dm = 20`
- Graded step 1, Cost the original bundle at the new price: evaluate 6*10 + 2*20 = 100 dollars, the income needed for the original bundle to lie on the new budget line. *Why:* the bundle must satisfy the budget line written with the new price.
- Graded step 2, Subtract her original income: subtract the 80 dollars she already has from 100 to get 20 dollars of extra income. *Why:* the gap between the new cost and her income is the extra income required.

**Misconceptions Apollo watches for in this concept**

- *Inverts the price ratio.* States the slope of the budget line as p2/p1. With good 1 on the horizontal axis the slope is -p1/p2: buying one more unit of good 1 costs p1 dollars, which is p1/p2 units of good 2.
- *Thinks income changes the slope.* Believes that a change in income makes the budget line steeper or flatter. Income moves both intercepts in proportion, a parallel shift; only prices change the slope.
- *Confuses an intercept with a price.* Reads the intercepts as the prices themselves. Each intercept is income divided by that good's price: the most of the good the consumer could buy by spending everything on it.

## 3. Tangency condition

Folder `concepts/tangency_condition/` · textbook sections 5.3, 7.5, 7.6

Symbols: `x1` (quantity of good 1), `x2` (quantity of good 2), `p1` (price of good 1), `p2` (price of good 2), `m` (income), `MRS` (marginal rate of substitution (MU1/MU2)), `MU1` (marginal utility of good 1), `MU2` (marginal utility of good 2), `u` (utility).

### 3.1 Intro: `tangency_product_utility_optimum`

> A consumer has utility u(x1, x2) = x1*x2, income m = 40, and faces prices p1 = 2 and p2 = 1. Use the tangency condition together with the budget line to find how much of good 1 she buys at her optimal bundle, and say why her optimum is an interior bundle and not a corner.

**Answer:** `x1 = 10` · 7 graded items · given values `m = 40`, `p1 = 2`, `p2 = 1`

- Graded equation, MRS for u = x1*x2: `MRS = x2/x1`
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, When the tangency condition characterizes the optimum: the marginal rate of substitution is very large when the consumer has almost none of good one, falls toward zero as good two runs out, and declines smoothly in between, so the optimum is an interior bundle rather than a corner.
- Graded equation, Final answer for good 1 at the optimum: `x1 = 10`
- Graded step 1, Set the MRS equal to the price ratio: set x2/x1 = p1/p2 = 2, which gives x2 = 2*x1. *Why:* tangency fixes the ratio in which the two goods are bought.
- Graded step 2, Substitute into the budget line and solve: put x2 = 2*x1 into 2*x1 + x2 = 40 to get 4*x1 = 40, so x1 = 10 (and x2 = 20). *Why:* the optimal bundle must satisfy the tangency condition and exhaust income.

### 3.2 Standard: `tangency_adjust_from_bundle`

> A consumer has utility u(x1, x2) = x1^2 * x2, so her MRS is 2*x2/x1. Her income is m = 120 and prices are p1 = 4 and p2 = 2. She is currently buying the bundle (10, 40), which is on her budget line. Compare her MRS with the price ratio at that bundle, say which good she should buy more of and where she should stop adjusting, and find the quantity of good 2 at her optimal bundle.

**Answer:** `x2 = 20` · 9 graded items · given values `m = 120`, `p1 = 4`, `p2 = 2`

- Graded equation, MRS for u = x1^2 * x2: `MRS = 2*x2/x1`
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, Buy more of good 1 when she values it above the price ratio: at the starting bundle the marginal rate of substitution is 8 while the price ratio is 2, so she is willing to give up more of good two for a unit of good one than the market asks; she is better off moving along the budget line toward more of good one.
- Graded condition, Stop where the two rates are equal: as she buys more of good one her marginal rate of substitution falls, and the gains from moving stop exactly where it equals the price ratio.
- Graded equation, Final answer for good 2 at the optimum: `x2 = 20`
- Graded step 1, Compare the MRS with the price ratio at (10, 40): evaluate MRS = 2*40/10 = 8 and the price ratio 4/2 = 2; since 8 > 2 she should buy more of good 1 and less of good 2. *Why:* the comparison tells her which direction along the budget line raises utility.
- Graded step 2, Set the MRS equal to the price ratio: set 2*x2/x1 = 2, which gives x2 = x1. *Why:* tangency fixes the ratio in which the two goods are bought.
- Graded step 3, Substitute into the budget line and solve: put x1 = x2 into 4*x1 + 2*x2 = 120 to get 6*x2 = 120, so x2 = 20 (and x1 = 20). *Why:* the optimal bundle must satisfy the tangency condition and exhaust income.

### 3.3 Hard: `tangency_square_root_utility`

> A consumer has utility u(x1, x2) = sqrt(x1) + sqrt(x2), which has MRS = sqrt(x2/x1). Her income is m = 90 and prices are p1 = 6 and p2 = 3. Explain why the tangency condition applies and what it says about the last dollar spent on each good, then find the quantity of good 2 at her optimal bundle.

**Answer:** `x2 = 20` · 9 graded items · given values `m = 90`, `p1 = 6`, `p2 = 3`

- Graded equation, MRS for u = sqrt(x1) + sqrt(x2): `MRS = sqrt(x2/x1)`
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, When the tangency condition characterizes the optimum: the marginal rate of substitution is very large when the consumer has almost none of good one, falls toward zero as good two runs out, and declines smoothly in between, so the optimum is an interior bundle rather than a corner.
- Graded condition, Tangency equalizes the value of the last dollar: at the tangency the last dollar spent on good one adds exactly as much utility as the last dollar spent on good two, so no reallocation of spending can raise utility.
- Graded equation, Final answer for good 2 at the optimum: `x2 = 20`
- Graded step 1, Check that the optimum is interior: note that sqrt(x2/x1) is infinite at x1 = 0, zero at x2 = 0 and falls smoothly in between, so there is a tangency on the budget line. *Why:* the tangency condition only characterizes the optimum when the solution is interior.
- Graded step 2, Set the MRS equal to the price ratio: set sqrt(x2/x1) = 6/3 = 2 and square both sides to get x2 = 4*x1. *Why:* tangency fixes the ratio in which the two goods are bought.
- Graded step 3, Substitute into the budget line and solve: put x2 = 4*x1 into 6*x1 + 3*x2 = 90 to get 18*x1 = 90, so x1 = 5 and x2 = 20. *Why:* the optimal bundle must satisfy the tangency condition and exhaust income.

**Misconceptions Apollo watches for in this concept**

- *Stops at the tangency condition.* Treats MRS = p1/p2 as the answer. Tangency only gives the ratio of the goods; the bundle must also lie on the budget line, so the two equations are solved together.
- *Adjusts in the wrong direction.* When the MRS is above the price ratio, concludes the consumer should buy less of good 1. A high MRS means she values good 1 at more than the market charges for it, so she gains by buying more of it.
- *Sets the MRS equal to p2/p1.* Inverts the price ratio in the tangency condition. With MRS = MU1/MU2 the matching market rate is p1/p2.

## 4. Lagrange method for utility maximization

Folder `concepts/lagrange_utility_maximization/` · textbook sections 5.4, 7.7

Symbols: `x1` (quantity of good 1), `x2` (quantity of good 2), `p1` (price of good 1), `p2` (price of good 2), `m` (income), `lam` (Lagrange multiplier (written lam because lambda is not parseable)), `MU1` (marginal utility of good 1), `MU2` (marginal utility of good 2), `u` (utility), `a` (utility-function parameter on good 1), `b` (utility-function parameter on good 2), `L` (Lagrangian).

### 4.1 Intro: `lagrange_log_utility_good_one`

> A consumer has utility u(x1, x2) = ln(x1) + ln(x2), income m = 80, and faces prices p1 = 2 and p2 = 4. Set up the Lagrangian the way the textbook does, as utility plus the multiplier times (m - p1*x1 - p2*x2), write the three first-order conditions, and solve for her optimal quantity of good 1. Say what the first two conditions tell you about marginal utility per dollar.

**Answer:** `x1 = 20` · 10 graded items · given values `m = 80`, `p1 = 2`, `p2 = 4`

- Graded equation, Lagrangian for the utility maximization problem: `L(x1, x2, lam) = ln(x1) + ln(x2) + lam*(m - p1*x1 - p2*x2)`
- Graded equation, First-order condition for good 1: `1/x1 - lam*p1 = 0`
- Graded equation, First-order condition for good 2: `1/x2 - lam*p2 = 0`
- Graded equation, First-order condition for the multiplier (the budget constraint): `m - p1*x1 - p2*x2 = 0`
- Graded condition, Equal bang for the buck: the first two first-order conditions say that marginal utility per dollar is the same for both goods, and that common value is the Lagrange multiplier.
- Graded equation, Final answer for good 1: `x1 = 20`
- Graded step 1, Write the Lagrangian: write L = ln(x1) + ln(x2) + lam*(80 - 2*x1 - 4*x2): the objective plus the multiplier times income left over. *Why:* the Lagrangian turns the constrained problem into one whose first-order conditions can be solved.
- Graded step 2, Take the three first-order conditions: differentiate with respect to x1, x2 and lam and set each derivative to zero: 1/x1 = 2*lam, 1/x2 = 4*lam, and 2*x1 + 4*x2 = 80. *Why:* the optimum satisfies all three conditions at once.
- Graded step 3, Eliminate the multiplier: solve the first two conditions for lam and set them equal: 1/(2*x1) = 1/(4*x2), so x1 = 2*x2. *Why:* equal marginal utility per dollar gives the ratio of the two goods.
- Graded step 4, Substitute into the budget condition: put x2 = x1/2 into 2*x1 + 4*x2 = 80 to get 4*x1 = 80, so x1 = 20 (and x2 = 10). *Why:* the constraint condition turns the ratio into actual quantities.

### 4.2 Standard: `lagrange_multiplier_value`

> A consumer has utility u(x1, x2) = x1*x2, income m = 200, and faces prices p1 = 5 and p2 = 10. Use the Lagrange method, with the Lagrangian written as utility plus the multiplier times (m - p1*x1 - p2*x2), to find the value of the Lagrange multiplier at her optimum. Explain what that number means and how it relates to the marginal utility per dollar of each good.

**Answer:** `lam = 2` · 9 graded items · given values `m = 200`, `p1 = 5`, `p2 = 10`

- Graded equation, Lagrangian for the utility maximization problem: `L(x1, x2, lam) = x1*x2 + lam*(m - p1*x1 - p2*x2)`
- Graded equation, First-order condition for good 1: `x2 - lam*p1 = 0`
- Graded equation, First-order condition for good 2: `x1 - lam*p2 = 0`
- Graded equation, First-order condition for the multiplier (the budget constraint): `m - p1*x1 - p2*x2 = 0`
- Graded condition, Equal bang for the buck: the first two first-order conditions say that marginal utility per dollar is the same for both goods, and that common value is the Lagrange multiplier.
- Context, definition of *Lagrange multiplier*: measured in utils per dollar: the extra utility the consumer would get from one more dollar of income when she is optimizing.
- Graded equation, Final answer for the multiplier: `lam = 2`
- Graded step 1, Write the Lagrangian and take the first-order conditions: from L = x1*x2 + lam*(200 - 5*x1 - 10*x2) get x2 = 5*lam, x1 = 10*lam and 5*x1 + 10*x2 = 200. *Why:* the optimum satisfies all three conditions at once.
- Graded step 2, Solve for the optimal bundle: the first two conditions give x1 = 2*x2; substituting into the budget condition gives 20*x2 = 200, so x2 = 10 and x1 = 20. *Why:* the multiplier is evaluated at the optimal bundle.
- Graded step 3, Back out the multiplier and interpret it: use lam = MU1/p1 = x2/p1 = 10/5 = 2 (the same as MU2/p2 = 20/10): one more dollar of income would raise her utility by about 2 utils. *Why:* the multiplier is the common marginal utility per dollar and measures the value of extra income.

### 4.3 Hard: `lagrange_weighted_log_utility`

> A consumer has utility u(x1, x2) = a*ln(x1) + b*ln(x2) with a = 2 and b = 3. Her income is m = 100 and prices are p1 = 4 and p2 = 6. Use the Lagrange method, with the Lagrangian written as utility plus the multiplier times (m - p1*x1 - p2*x2), to find her optimal quantity of good 2. Show how the first-order conditions lead to equal marginal utility per dollar and to the tangency condition.

**Answer:** `x2 = 10` · 10 graded items · given values `a = 2`, `b = 3`, `m = 100`, `p1 = 4`, `p2 = 6`

- Graded equation, Lagrangian for the utility maximization problem: `L(x1, x2, lam) = a*ln(x1) + b*ln(x2) + lam*(m - p1*x1 - p2*x2)`
- Graded equation, First-order condition for good 1: `a/x1 - lam*p1 = 0`
- Graded equation, First-order condition for good 2: `b/x2 - lam*p2 = 0`
- Graded equation, First-order condition for the multiplier (the budget constraint): `m - p1*x1 - p2*x2 = 0`
- Graded condition, Equal bang for the buck: the first two first-order conditions say that marginal utility per dollar is the same for both goods, and that common value is the Lagrange multiplier.
- Graded condition, The first-order conditions imply the tangency condition: dividing the first first-order condition by the second removes the Lagrange multiplier and leaves the ratio of marginal utilities equal to the price ratio, which is the tangency condition; the third condition is the budget line.
- Graded equation, Final answer for good 2: `x2 = 10`
- Graded step 1, Write the Lagrangian and take the first-order conditions: from L = 2*ln(x1) + 3*ln(x2) + lam*(100 - 4*x1 - 6*x2) get 2/x1 = 4*lam, 3/x2 = 6*lam and 4*x1 + 6*x2 = 100. *Why:* the optimum satisfies all three conditions at once.
- Graded step 2, Eliminate the multiplier: divide the first condition by the second: (2/x1)/(3/x2) = 4/6, which simplifies to x1 = x2; this is MRS = p1/p2. *Why:* equal marginal utility per dollar gives the ratio of the two goods.
- Graded step 3, Substitute into the budget condition: put x1 = x2 into 4*x1 + 6*x2 = 100 to get 10*x2 = 100, so x2 = 10 (and x1 = 10). *Why:* the constraint condition turns the ratio into actual quantities.

**Misconceptions Apollo watches for in this concept**

- *Forgets the constraint condition.* Uses only the two first-order conditions for the goods. They give only the ratio of the goods (and the multiplier as a function of the quantities); the third condition (the budget constraint) is needed to find the quantities and the value of the multiplier.
- *Reads the multiplier as a price or as income.* Interprets the Lagrange multiplier as a price, a quantity, or the consumer's income. It is measured in utils per dollar: the utility gained from one more dollar of income at the optimum.
- *Adds spending instead of subtracting it.* Writes the constraint term as m + p1*x1 + p2*x2, adding spending to income instead of subtracting it, so the first-order conditions read MU + lam*p = 0, which positive prices and marginal utilities cannot satisfy. (Writing the term as p1*x1 + p2*x2 - m is a different, valid convention that only flips the sign of the multiplier; this course writes m - p1*x1 - p2*x2, which makes the multiplier positive.)

## 5. Cobb-Douglas demand

Folder `concepts/cobb_douglas_demand/` · textbook sections 4.11, 8.2

Symbols: `x1` (quantity of good 1), `x2` (quantity of good 2), `p1` (price of good 1), `p2` (price of good 2), `m` (income), `a` (utility-function parameter on good 1), `b` (utility-function parameter on good 2), `MRS` (marginal rate of substitution (MU1/MU2)), `u` (utility).

### 5.1 Intro: `cobb_douglas_demand_equal_exponents`

> A consumer has the Cobb-Douglas utility function u(x1, x2) = x1^a * x2^b with a = 1 and b = 1. Her income is m = 120 and prices are p1 = 4 and p2 = 6. Starting from the MRS, derive her optimal quantity of good 1, and say why you can be sure she buys some of both goods.

**Answer:** `x1 = 15` · 7 graded items · given values `a = 1`, `b = 1`, `m = 120`, `p1 = 4`, `p2 = 6`

- Graded equation, Cobb-Douglas MRS: `MRS = a*x2/(b*x1)`
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, Cobb-Douglas optima are always interior: with Cobb-Douglas preferences the marginal rate of substitution is infinite when there is none of good one and zero when there is none of good two, so the consumer always buys some of both goods and the tangency condition applies.
- Graded equation, Final answer for the demand for good 1: `x1 = 15`
- Graded step 1, Set the MRS equal to the price ratio: set a*x2/(b*x1) = p1/p2, i.e. x2/x1 = 4/6, which gives x2 = (2/3)*x1. *Why:* tangency gives good 2 in terms of good 1.
- Graded step 2, Substitute into the budget line and solve: put x2 = (2/3)*x1 into 4*x1 + 6*x2 = 120 to get 8*x1 = 120, so x1 = 15. *Why:* the budget line turns the ratio into the quantity demanded.

### 5.2 Standard: `cobb_douglas_demand_unequal_exponents`

> A consumer has the Cobb-Douglas utility function u(x1, x2) = x1^a * x2^b with a = 1 and b = 3. Her income is m = 80 and prices are p1 = 5 and p2 = 3. Use the tangency condition and the budget line to derive her demand function for good 2 in terms of a, b, m and p2. Then evaluate it to find her optimal quantity of good 2, and say what fraction of her income she spends on each good and whether those fractions would change if prices changed.

**Answer:** `x2 = 20` · 9 graded items · given values `a = 1`, `b = 3`, `m = 80`, `p1 = 5`, `p2 = 3`

- Graded equation, Cobb-Douglas MRS: `MRS = a*x2/(b*x1)`
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded equation, Cobb-Douglas demand function for good 2: `x2 = b/(a + b)*m/p2`
- Graded condition, Constant expenditure shares: the consumer spends a fixed fraction of income on each good, equal to that good's exponent divided by the sum of the exponents, whatever the prices are.
- Graded equation, Final answer for the demand for good 2: `x2 = 20`
- Graded step 1, Set the MRS equal to the price ratio: set x2/(3*x1) = 5/3, which gives x2 = 5*x1, i.e. x1 = x2/5. *Why:* tangency gives one good in terms of the other.
- Graded step 2, Substitute into the budget line: put x1 = x2/5 into 5*x1 + 3*x2 = 80 to get 4*x2 = 80; in general p2*x2 = b/(a + b)*m. *Why:* the budget line turns the ratio into the demand function.
- Graded step 3, Evaluate the demand and read off the shares: x2 = (3/4)*80/3 = 20; she spends 60 dollars, three quarters of her income, on good 2 and one quarter (20 dollars, 4 units) on good 1. *Why:* the demand function shows the fixed share of income going to each good.

### 5.3 Hard: `cobb_douglas_infer_exponent`

> A consumer with Cobb-Douglas utility u(x1, x2) = x1^a * x2^b has income m = 100 and faces prices p1 = 2 and p2 = 4. You observe that she buys x1 = 30 units of good 1, and you know that a = 3. Use the share of her income that she spends on good 1 to work out what b must be, and explain why that share reveals the exponents. Then say how much of good 2 she buys, and whether her purchases of good 1 would be different if the price of good 2 were different.

**Answer:** `b = 2` · 7 graded items · given values `a = 3`, `m = 100`, `p1 = 2`, `p2 = 4`, `x1 = 30`

- Graded equation, Spending on good 1 is share a/(a + b) of income: `p1*x1 = a/(a + b)*m`
- Graded condition, Constant expenditure shares: the consumer spends a fixed fraction of income on each good, equal to that good's exponent divided by the sum of the exponents, whatever the prices are.
- Graded condition, Demand depends only on the good's own price and income: because the expenditure share is fixed, the quantity of each good depends on income and that good's own price and not on the price of the other good.
- Graded equation, Final answer for the exponent on good 2: `b = 2`
- Graded step 1, Compute the share of income spent on good 1: spending on good 1 is 2*30 = 60 dollars, which is 60/100 = 0.6 of her income. *Why:* with Cobb-Douglas preferences the observed share reveals the exponents.
- Graded step 2, Solve the share equation for the unknown exponent: set 3/(3 + b) = 0.6, so 3 + b = 5 and b = 2. *Why:* the share equals the exponent over the sum of the exponents.
- Graded step 3, Use the exponent to find good 2: the remaining share 2/5 of income, 40 dollars, goes to good 2, so she buys 40/4 = 10 units of good 2. *Why:* the same shares give the demand for the other good.

**Misconceptions Apollo watches for in this concept**

- *Uses the exponent itself as the share.* Spends fraction a of income on good 1 without dividing by a + b. The share is a/(a + b); the exponents are shares only when they happen to sum to one.
- *Thinks the other price affects demand.* Believes the Cobb-Douglas demand for good 1 changes when the price of good 2 changes. Each demand depends only on income and the good's own price, because the expenditure share is fixed.
- *Divides spending by the wrong price.* Finds the dollars spent on a good correctly but converts them to a quantity using the other good's price.

## 6. Perfect substitutes and perfect complements

Folder `concepts/corner_and_kink_demand/` · textbook sections 4.9, 4.10, 6.1, 6.2, 8.3, 8.4

Symbols: `x1` (quantity of good 1), `x2` (quantity of good 2), `p1` (price of good 1), `p2` (price of good 2), `m` (income), `a` (utility-function parameter on good 1), `b` (utility-function parameter on good 2), `MRS` (marginal rate of substitution (MU1/MU2)), `u` (utility).

### 6.1 Intro: `perfect_substitutes_corner`

> A consumer regards two goods as perfect substitutes, with utility u(x1, x2) = a*x1 + b*x2 where a = 2 and b = 1. Her income is m = 60 and prices are p1 = 3 and p2 = 2. Find how much of good 1 she buys and explain why she does not buy both goods.

**Answer:** `x1 = 20` · 6 graded items · given values `a = 2`, `b = 1`, `m = 60`, `p1 = 3`, `p2 = 2`

- Context, definition of *corner solution*: an optimal bundle on the boundary of the budget set, containing none of one of the goods.
- Graded condition, Compare the constant rate of substitution with the price ratio: the marginal rate of substitution is the constant 2 at every bundle while the price ratio is 1.5, so a unit of good one is always worth more to her than it costs in units of good two; the two rates never become equal.
- Graded condition, No tangency, so calculus does not locate the optimum: because the marginal rate of substitution never equals the price ratio there is no tangency point, and the best bundle is at the end of the budget line where she buys only good one.
- Graded equation, All income is spent on good 1: `p1*x1 = m`
- Graded equation, Final answer for the demand for good 1: `x1 = 20`
- Graded step 1, Compare the MRS with the price ratio: compute MRS = a/b = 2 and p1/p2 = 3/2 = 1.5; since 2 > 1.5, good 1 gives more utility per dollar. *Why:* the comparison decides which corner of the budget line is best.
- Graded step 2, Spend everything on good 1: set x2 = 0 and spend all income on good 1: x1 = m/p1 = 60/3 = 20. *Why:* the optimum is the horizontal intercept of the budget line.

### 6.2 Standard: `perfect_complements_kink`

> A consumer treats two goods as perfect complements, with utility u(x1, x2) = min{x1/a, x2/b} where a = 1 and b = 2 (each unit of good 1 is used with two units of good 2). Her income is m = 100 and prices are p1 = 4 and p2 = 3. Explain why the tangency condition cannot be used here, state the condition her optimal bundle satisfies instead, and use it with the budget line to find her optimal quantity of good 1.

**Answer:** `x1 = 10` · 7 graded items · given values `a = 1`, `b = 2`, `m = 100`, `p1 = 4`, `p2 = 3`

- Context, definition of *perfect complements utility function*: u(x1, x2) = min{x1/a, x2/b}: utility is set by whichever good is scarcer relative to the proportions a and b, so the indifference curves are L-shaped.
- Graded condition, The optimum is at the kink: extra units of one good add nothing unless matched by the other, so any bundle off the kink wastes money and the best bundle has the two terms inside the minimum equal.
- Graded equation, Kink condition: `x1/a = x2/b`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, No rate of substitution is defined at the kink: the indifference curves are L-shaped, so the marginal rate of substitution is not defined at the kink and the tangency condition cannot be used.
- Graded equation, Final answer for the demand for good 1: `x1 = 10`
- Graded step 1, Equate the two terms inside the minimum: set x1/1 = x2/2, which gives x2 = 2*x1. *Why:* the kink gives the proportion in which the goods are bought.
- Graded step 2, Substitute into the budget line and solve: put x2 = 2*x1 into 4*x1 + 3*x2 = 100 to get 10*x1 = 100, so x1 = 10 (and x2 = 20); each bundle of one unit of good 1 and two of good 2 costs 10 dollars. *Why:* the budget line determines how many matched bundles she can afford.

### 6.3 Hard: `perfect_substitutes_switch_price`

> A consumer has perfect-substitutes utility u(x1, x2) = a*x1 + b*x2 with a = 3 and b = 2. The price of good 2 is p2 = 4. What is the highest price of good 1 at which she is still willing to buy good 1? Describe her demand for good 1 when its price is below, at, and above that level.

**Answer:** `p1 = 6` · 9 graded items · given values `a = 3`, `b = 2`, `p2 = 4`

- Graded condition, Compare the constant rate of substitution with the price ratio: with perfect substitutes the marginal rate of substitution is the same at every bundle, so which good she buys depends only on whether that rate is above or below the price ratio.
- Graded equation, Switch point: constant MRS equals the price ratio: `a/b = p1/p2`
- Graded condition, Below the switch price she buys only good 1: when good one is cheaper than the switch price its utility per dollar is higher, so she spends all her income on good one.
- Graded condition, Above the switch price she buys only good 2: when good one costs more than the switch price she spends all her income on good two and buys none of good one.
- Graded condition, At the switch price any bundle on the budget line is optimal: exactly at the switch price the indifference curves and the budget line have the same slope, so every bundle on the budget line gives the same utility and her demand is not a single quantity.
- Graded equation, Final answer for the switch price: `p1 = 6`
- Graded step 1, Write down the constant MRS: the MRS is MU1/MU2 = a/b = 3/2 at every bundle. *Why:* the switch happens where the price ratio equals this constant.
- Graded step 2, Set the MRS equal to the price ratio and solve for the price: set 3/2 = p1/4, so p1 = 6. *Why:* this is the price at which she is exactly indifferent between the goods.
- Graded step 3, Describe demand on each side of the switch price: below 6 she buys only good 1 (all her income divided by its price), above 6 she buys none, and at exactly 6 any bundle on her budget line is optimal. *Why:* the demand function for perfect substitutes is piecewise.

**Misconceptions Apollo watches for in this concept**

- *Forces a tangency where calculus does not apply.* Sets the MRS equal to the price ratio and tries to solve it for the quantities, even when the MRS is constant or undefined at the kink. With perfect substitutes the two rates generally never match, and with perfect complements the optimum is at the kink, not at a tangency.
- *Splits income between perfect substitutes.* Buys some of both perfect substitutes, for example half the income on each. Unless the MRS exactly equals the price ratio, the consumer does best by spending everything on the good with more utility per dollar.
- *Assumes complements are bought one for one.* Sets x1 = x2 for any perfect-complements utility function. The kink is where x1/a = x2/b, so the goods are bought in the ratio a to b, which is one for one only when a equals b.

## 7. Quasilinear demand

Folder `concepts/quasilinear_demand/` · textbook sections 4.13, 8.5

Symbols: `x1` (quantity of good 1), `x2` (dollars spent on other goods (its price is 1)), `p1` (price of good 1), `p2` (price of good 2), `m` (income), `a` (utility-function parameter on good 1), `MRS` (marginal rate of substitution (MU1/MU2)), `u` (utility).

### 7.1 Intro: `quasilinear_interior_good_one`

> A consumer has the quasilinear utility function u(x1, x2) = a*ln(x1) + x2 with a = 20, where good 2 is dollars spent on other goods (so p2 = 1). Her income is m = 50 and the price of good 1 is p1 = 4. Find how much of good 1 she buys, say what her MRS measures when good 2 is dollars, and check that this is an interior solution.

**Answer:** `x1 = 5` · 7 graded items · given values `a = 20`, `m = 50`, `p1 = 4`, `p2 = 1`

- Graded equation, Quasilinear MRS: `MRS = a/x1`
- Graded condition, Good 2 is dollars spent on other goods: good two is measured in dollars spent on everything else, so its price is one and the marginal rate of substitution is the marginal willingness to pay for good one.
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded condition, The tangency bundle is affordable: her income of 50 is more than the 20 dollars the tangency quantity costs, so she can buy it and still have money left for other goods; the solution is interior.
- Graded equation, Final answer for the demand for good 1: `x1 = 5`
- Graded step 1, Set the MRS equal to the price: set a/x1 = p1, i.e. 20/x1 = 4, and solve to get x1 = 5. *Why:* she buys good 1 until her marginal willingness to pay falls to the price.
- Graded step 2, Check that the bundle is affordable: 5 units cost 4*5 = 20 dollars, which is less than her income of 50, leaving 30 dollars for other goods, so x1 = 5 is her demand. *Why:* the tangency solution is only valid when it leaves a non-negative amount of good 2.

### 7.2 Standard: `quasilinear_interior_good_two`

> A consumer has the quasilinear utility function u(x1, x2) = a*ln(x1) + x2 with a = 30, where good 2 is dollars spent on other goods (p2 = 1). Her income is m = 100 and the price of good 1 is p1 = 5. How many dollars does she spend on other goods? Check that she can afford the tangency quantity of good 1. What would happen to her purchases of good 1 if her income rose to 150?

**Answer:** `x2 = 70` · 9 graded items · given values `a = 30`, `m = 100`, `p1 = 5`, `p2 = 1`

- Graded equation, Quasilinear MRS: `MRS = a/x1`
- Graded equation, Tangency condition: `MRS = p1/p2`
- Graded equation, Budget line: `p1*x1 + p2*x2 = m`
- Graded condition, The tangency bundle is affordable: income is larger than the 30 dollars the tangency quantity costs, so the solution is interior and the tangency condition applies.
- Graded condition, No income effect on good 1 at an interior solution: the tangency condition does not involve income, so at an interior solution extra income leaves the quantity of good one unchanged and is all spent on other goods.
- Graded equation, Final answer for dollars spent on other goods: `x2 = 70`
- Graded step 1, Set the MRS equal to the price: set 30/x1 = 5 to get x1 = 6, which costs 30 dollars. *Why:* she buys good 1 until her marginal willingness to pay falls to the price.
- Graded step 2, Use the budget line for good 2: put x1 = 6 into 5*x1 + x2 = 100 to get x2 = 100 - 30 = 70 dollars on other goods. *Why:* whatever income is left after buying good 1 goes to other goods.
- Graded step 3, Say what a higher income does: with income 150 she still buys x1 = 6, because a/p1 does not depend on m; the extra 50 dollars all goes to other goods. *Why:* quasilinear demand for good 1 has no income effect at an interior solution.

### 7.3 Hard: `quasilinear_corner_low_income`

> A consumer has the quasilinear utility function u(x1, x2) = a*ln(x1) + x2 with a = 60, where good 2 is dollars spent on other goods (p2 = 1). Her income is m = 45 and the price of good 1 is p1 = 3. Find how much of good 1 she buys and justify your answer. At the bundle she buys, is her marginal willingness to pay for good 1 above, below or equal to its price?

**Answer:** `x1 = 15` · 7 graded items · given values `a = 60`, `m = 45`, `p1 = 3`, `p2 = 1`

- Context, definition of *Lagrange (tangency) solution*: the quantity of good 1 at which the marginal willingness to pay equals the price, a/p1, which is the consumer's demand only if she can afford it.
- Graded condition, The tangency bundle is not affordable: the tangency quantity is 20 units and would cost 60 dollars, more than her income of 45, so it would require a negative amount of other goods; the tangency solution is not feasible.
- Graded condition, At the corner her willingness to pay still exceeds the price: even when she spends all her income on good one her marginal willingness to pay, 4 dollars, is above the price of 3, so she would like more of good one but has run out of money.
- Graded equation, All income is spent on good 1: `p1*x1 = m`
- Graded equation, Final answer for the demand for good 1: `x1 = 15`
- Graded step 1, Find the tangency candidate: set MRS = a/x1 equal to p1: 60/x1 = 3 gives a candidate of 20 units. *Why:* the tangency solution is the first thing to try.
- Graded step 2, Check whether she can afford it: 20 units would cost 3*20 = 60 dollars but she only has 45, so the candidate would need x2 = m - a = -15, which is impossible. *Why:* the tangency solution is only valid when it leaves a non-negative amount of good 2.
- Graded step 3, Spend everything on good 1: set x2 = 0 and spend all income on good 1: x1 = m/p1 = 45/3 = 15. *Why:* when income is below a the optimum is the corner on the horizontal axis.

**Misconceptions Apollo watches for in this concept**

- *Never checks affordability.* Reports the tangency quantity a/p1 without checking that the consumer can pay for it. When income is below a the tangency bundle would need a negative amount of good 2, so the optimum is the corner where all income goes to good 1.
- *Thinks more income always buys more of good 1.* Believes extra income raises the demand for good 1. Once the consumer is at an interior solution the demand for good 1 does not depend on income; all extra income goes to good 2.
- *Puts good 2 into the MRS.* Writes an MRS that depends on x2, as with Cobb-Douglas. Utility is linear in good 2, so MU2 is 1 and the MRS depends only on x1.

## 8. Income and substitution effects (Hicks decomposition)

Folder `concepts/hicks_decomposition/` · textbook sections 9.1, 9.2, 9.3, 9.7

Symbols: `x1A` (good 1 at bundle A (initial optimum)), `x2A` (good 2 at bundle A (initial optimum)), `x1B` (good 1 at bundle B (Hicks decomposition bundle)), `x2B` (good 2 at bundle B (Hicks decomposition bundle)), `x1C` (good 1 at bundle C (final optimum)), `x2C` (good 2 at bundle C (final optimum)), `p1` (initial price of good 1), `p1new` (price of good 1 after the price change), `p2` (price of good 2), `m` (income), `U` (initial utility level (the indifference curve through bundle A)), `SE` (substitution effect on good 1), `IE` (income effect on good 1), `TE` (total effect on good 1), `MRS` (marginal rate of substitution (MU1/MU2)), `x1` (quantity of good 1), `x2` (quantity of good 2), `u` (utility).

### 8.1 Intro: `hicks_total_effect_product_utility`

> A consumer has utility u(x1, x2) = x1*x2, so her MRS is x2/x1. Her income is m = 120 and the price of good 2 is p2 = 2. The price of good 1 rises from p1 = 2 to 5. Find bundle A (her choice before the change), bundle C (her choice after), and the total effect of the price change on her consumption of good 1, measured as the change in x1 (the new quantity minus the old one). Say which two bundles the total effect compares.

**Answer:** `TE = -18` · 10 graded items · given values `m = 120`, `p1 = 2`, `p1new = 5`, `p2 = 2`

- Graded equation, Tangency at bundle A (initial prices): `x2A/x1A = p1/p2`
- Graded equation, Initial budget line through bundle A: `p1*x1A + p2*x2A = m`
- Graded equation, Tangency at bundle C (new prices): `x2C/x1C = p1new/p2`
- Graded equation, New budget line through bundle C: `p1new*x1C + p2*x2C = m`
- Graded equation, Total effect on good 1: `TE = x1C - x1A`
- Graded condition, The total effect is the move from A to C: the total effect compares the utility-maximizing bundles before and after the price change, with income unchanged.
- Graded equation, Final answer for the total effect: `TE = -18`
- Graded step 1, Find bundle A at the initial prices: tangency x2/x1 = 2/2 gives x2 = x1; the budget line 2*x1 + 2*x2 = 120 then gives A = (30, 30). *Why:* bundle A is the starting point of the comparison.
- Graded step 2, Find bundle C at the new prices: tangency x2/x1 = 5/2 gives x2 = 2.5*x1; the budget line 5*x1 + 2*x2 = 120 then gives C = (12, 30). *Why:* bundle C is where she ends up after the price change.
- Graded step 3, Subtract to get the total effect: the total effect on good 1 is 12 - 30 = -18: she buys 18 fewer units. *Why:* the total effect is the full change in consumption caused by the price change.

### 8.2 Standard: `hicks_decomposition_bundle`

> A consumer has utility u(x1, x2) = sqrt(x1) + sqrt(x2), which has MRS = sqrt(x2/x1). At the initial prices she chooses bundle A = (36, 36) and reaches utility U = 12. The price of good 1 then rises from 3 to 6 while the price of good 2 stays at p2 = 3. State the two things that define the Hicks decomposition bundle B, then find the quantity of good 1 in it.

**Answer:** `x1B = 16` · 6 graded items · given values `U = 12`, `p1 = 3`, `p1new = 6`, `p2 = 3`, `x1A = 36`, `x2A = 36`

- Context, definition of *Hicks decomposition bundle B*: the bundle that minimizes the cost of reaching the initial utility level at the new prices; it separates the substitution effect (A to B) from the income effect (B to C).
- Graded condition, Bundle B: initial utility, new prices: the decomposition bundle lies on the initial indifference curve, so it gives the initial level of utility, but it is tangent to a budget line with the new price ratio.
- Graded equation, Tangency at bundle B (new prices): `sqrt(x2B/x1B) = p1new/p2`
- Graded equation, Utility constraint: bundle B gives the initial utility: `sqrt(x1B) + sqrt(x2B) = U`
- Graded equation, Final answer for good 1 at bundle B: `x1B = 16`
- Graded step 1, Write the tangency condition at the new prices: set sqrt(x2/x1) = 6/3 = 2 and square both sides to get x2 = 4*x1. *Why:* bundle B is a cost-minimizing bundle at the new price ratio.
- Graded step 2, Substitute into the utility constraint and solve: put x2 = 4*x1 into sqrt(x1) + sqrt(x2) = 12 to get 3*sqrt(x1) = 12, so sqrt(x1) = 4 and x1 = 16 (and x2 = 64). *Why:* bundle B must give the same utility as bundle A.

### 8.3 Hard: `hicks_income_effect`

> A consumer has utility u(x1, x2) = sqrt(x1) + sqrt(x2), which has MRS = sqrt(x2/x1). Her income is m = 216 and the price of good 2 is p2 = 3. At the initial price p1 = 3 she chooses bundle A, which contains x1 = 36 units of good 1 and gives utility U = 12. The price of good 1 then rises to 6. Find bundles B and C, then report the substitution effect, the total effect and the income effect on good 1, each as a change in x1 (the later bundle minus the earlier one), and check that the two effects add up to the total. Explain why the move from B to C is a pure income effect.

**Answer:** `IE = -4` · 15 graded items · given values `m = 216`, `p1 = 3`, `p1new = 6`, `p2 = 3`, `U = 12`, `x1A = 36`

- Context, definition of *Hicks decomposition bundle B*: the bundle that minimizes the cost of reaching the initial utility level at the new prices; it separates the substitution effect (A to B) from the income effect (B to C).
- Graded condition, Bundle B: initial utility, new prices: the decomposition bundle lies on the initial indifference curve, so it gives the initial level of utility, but it is tangent to a budget line with the new price ratio.
- Graded equation, Tangency at bundle B (new prices): `sqrt(x2B/x1B) = p1new/p2`
- Graded equation, Utility constraint: bundle B gives the initial utility: `sqrt(x1B) + sqrt(x2B) = U`
- Graded equation, Tangency at bundle C (new prices): `sqrt(x2C/x1C) = p1new/p2`
- Graded equation, New budget line through bundle C: `p1new*x1C + p2*x2C = m`
- Graded equation, Substitution effect on good 1 (A to B): `SE = x1B - x1A`
- Graded equation, Total effect on good 1 (A to C): `TE = x1C - x1A`
- Graded equation, Income effect on good 1 (B to C): `IE = x1C - x1B`
- Graded equation, Total effect is substitution effect plus income effect: `TE = SE + IE`
- Graded condition, The income effect is a parallel shift: bundles B and C face the same new prices, so the move between them is caused only by the fall in purchasing power: a parallel shift of the budget line.
- Graded equation, Final answer for the income effect: `IE = -4`
- Graded step 1, Find bundle B: the new tangency sqrt(x2/x1) = 2 gives x2 = 4*x1; the utility constraint sqrt(x1) + 2*sqrt(x1) = 12 gives x1 = 16, so B = (16, 64). *Why:* bundle B isolates the effect of the change in relative prices.
- Graded step 2, Find bundle C: the same tangency x2 = 4*x1 with the new budget line 6*x1 + 3*x2 = 216 gives 18*x1 = 216, so C = (12, 48). *Why:* bundle C is her actual choice after the price change.
- Graded step 3, Compute the substitution and total effects: the substitution effect is 16 - 36 = -20 and the total effect is 12 - 36 = -24. *Why:* the two differences are measured from bundle A.
- Graded step 4, Find the income effect and check the sum: the income effect is the move from B to C: 12 - 16 = -4, which is also the total effect minus the substitution effect, -24 - (-20) = -4. *Why:* what is left of the total effect after the substitution effect is the income effect.

**Misconceptions Apollo watches for in this concept**

- *Puts bundle B on the new budget line.* Finds bundle B by using the consumer's actual income at the new prices. That gives bundle C, not B. Bundle B lies on the initial indifference curve, where it is tangent to a line with the new price ratio; what it costs is whatever that bundle happens to cost, not the consumer's income.
- *Swaps the substitution and income effects.* Calls the move from B to C the substitution effect and A to B the income effect. The substitution effect holds utility fixed while the price ratio changes (A to B); the income effect holds prices fixed while purchasing power changes (B to C).
- *Uses the old price ratio at bundle B.* Applies the tangency condition at bundle B with the initial prices. Bundle B is the cheapest way to reach the initial utility at the new prices, so its tangency uses the new price ratio.
