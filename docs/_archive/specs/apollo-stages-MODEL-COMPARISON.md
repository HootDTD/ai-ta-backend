# Model-written problems: which model writes them (2026-12-24)

**Picked: `gpt-6.2-sol` at high effort.** It passed 9 of 10, `gpt-6.3-astra` at
medium passed 7, and it cost about a third as much per problem.

**Still open: Ishaan's read of the problems below.** The spec picks the winner
by pass share and his read. Only the first is done, so the pin is provisional
until then.

## How it was run

- Ten briefs from the packaged problems (three subjects, one set with no
  equations), no course excerpts, nothing written to a database.
- Both writers got the same briefs, prompt, 14,000-token cap and 420 s timeout.
  The checks were the same calls on `gpt-6.2-sol` for both.
- Before that, two other briefs shaped nothing: both passed first time, so the
  prompt was not changed.
- Command: `python -m scripts.apollo_stage_problems compare`.

## Results

10 of 10 briefs were finished by both candidates. The table counts only those.

| Writer | Passed | Repairs | Tokens in / out per problem | USD per problem | USD per passing problem | Seconds per problem |
|---|---|---|---|---|---|---|
| gpt-6.2-sol high | 9/10 | 1 | 8296 / 6039 | 0.0699 | 0.0777 | 71 |
| gpt-6.3-astra medium | 7/10 | 2 | 8933 / 3963 | 0.1914 | 0.2734 | 56 |

"USD per problem" is writing and checking together.

## Failures

- gpt-6.3-astra medium, comparison_tests standard, discarded: cold_solve: the blind solve lacks choose_comparison, compute_limit, finite_positive_limit, conclude
- gpt-6.3-astra medium, bernoulli_principle hard, discarded: numbers: step 3 check Q2: claimed_value 0.0947924047583556 of Q2 disagrees with the expression, which gives 0.0947924
- gpt-6.2-sol high, comparison_tests hard, discarded: cold_solve: the blind solve lacks bound
- gpt-6.3-astra medium, comparison_tests hard, discarded: cold_solve: the blind solve lacks choose_comparison, normalize_ratio, evaluate_limit, conclude

## What the failures mean

- Three of the four are problems with no equations, thrown away because the
  blind solver took another valid route (a direct comparison where the script
  used the limit comparison test, or a different bound). They came from a rule
  that asked for every reference idea. That rule has since been replaced: the
  check now asks whether the blind solve reaches the same conclusion by valid
  reasoning.
- The `numbers` failure is an arithmetic slip in the 11th digit. The model
  claimed 16 digits (0.0947924047583556; the value is 0.0947924047590312), and
  the rounding rule holds a claimed value to the digits written. With it counted
  as a pass, `gpt-6.3-astra` would have 8 of 10, so the choice stands.

## Discards from the replaced rule

| Writer | Discards | From the replaced rule |
|---|---|---|
| gpt-6.2-sol high | 1 | 1 (comparison_tests hard) |
| gpt-6.3-astra medium | 3 | 2 (comparison_tests standard and hard) |

They do not decide the choice of model:

| Reading | gpt-6.2-sol high | gpt-6.3-astra medium |
|---|---|---|
| As run | 9/10 | 7/10 |
| Without the two briefs that had such a discard | 8/8 | 7/8 |
| With those three counted as passes | 10/10 | 9/10 |

What separates the writers is then one brief (the arithmetic slip above), too
small to rank them on quality. `gpt-6.2-sol` stays because it costs about a
third as much per problem and is no worse on any reading.

No brief was run again. The new comparison call was sent to the real API later,
in the end-to-end run on the local stack, where one problem with no equations
passed it. That run also threw away both `hard` Bernoulli jobs (format: an
under-determined equation system, and a LaTeX name the reader refuses), about
0.18 USD each, so expect a lower pass share on hard problems than the table shows.

## Spend

| Run | Model | USD |
|---|---|---|
| Smoke (2 problems) | `gpt-6.2-sol`, writing and checking | 0.1054 |
| Comparison | `gpt-6.2-sol`: its own 10 problems, and every check | 0.7337 |
| Comparison | `gpt-6.3-astra`: writing 10 problems | 1.8791 |
| **Total** | | **2.72** of a 6 USD limit |

## Pins set

| Call | Cap (tokens) | Timeout (s) | Largest measured |
|---|---|---|---|
| `problem_writer` | 27,000 | 310 | 9,023 tokens, 101 s |
| `cold_solve` | 1,800 | 30 | 578 tokens, 7 s |
| `idea_compare` | 1,000 | 30 | 111 tokens, 3 s (the replaced rule's reply) |
| `leak_judge` | 1,000 | 30 | 26 tokens, 1.5 s |

The step scripts of hand-written problems do not need rewriting: the winner is
the model that wrote them.

## Limits of this

- Ten problems each is a small sample. 9 against 7 is two problems.
- No check judges whether a problem suits its concept or difficulty. That is
  what the read is for.
- The briefs carried no course material, which real jobs will.

## Before authoring runs on staging

The Railway staging worker service deploys from `main`, so the authoring worker
will not run on staging until that service follows `staging`.

## Every problem

### bernoulli_principle standard, gpt-6.2-sol high

Result: passed

A steady jet of incompressible water rises vertically from a fountain nozzle. At elevation h_lo = 0.30 m above the nozzle, its cross-sectional area is A_lo = 0.00120 m². Farther up the same rising jet, at elevation h_hi = 1.00 m, its area is A_hi = 0.00160 m². The jet is exposed to the same atmospheric pressure at both sections; take that pressure as the gauge-pressure reference. Assume the jet stays intact, the speed is uniform across each section, and energy losses and surface tension are negligible. Use g = 9.80 m/s². What is the volumetric flow rate Q, in m³/s?

Given: h_lo=0.3, h_hi=1.0, A_lo=0.0012, A_hi=0.0016, g=9.8
Asked for: Q
Answer: Q = 0.006720 m^3/s

- variable_mapping: Elevation of the lower measured section above the nozzle
- variable_mapping: Elevation of the upper measured section above the nozzle
- variable_mapping: Cross-sectional area of the lower measured section
- variable_mapping: Cross-sectional area of the upper measured section
- variable_mapping: Speed at the lower measured section
- variable_mapping: Speed at the upper measured section
- variable_mapping: Gauge pressure at the lower measured section
- variable_mapping: Gauge pressure at the upper measured section
- condition: The water flows steadily and is incompressible, the measured sections are on the same intact jet, and energy losses and surface tension are negligible.
- simplification: Both gauge-pressure terms are zero, leaving only the kinetic and gravitational terms.
- equation: v_lo**2/2 + g*h_lo = v_hi**2/2 + g*h_hi
- equation: A_lo*v_lo = A_hi*v_hi
- simplification: Replace the upper speed in the energy balance with its area-ratio expression from continuity so the balance contains only the lower speed.
- equation: v_lo = sqrt(2*g*(h_hi-h_lo)/(1-(A_lo/A_hi)**2))
- procedure_step: Use the positive square root to find v_lo = 5.60 m/s. Then use v_hi = A_lo*v_lo/A_hi to find v_hi = 4.20 m/s.
- equation: Q = A_hi*v_hi
- procedure_step: Multiply the upper section's area by its speed to obtain Q = 0.00672 m³/s.

### bernoulli_principle standard, gpt-6.3-astra medium

Result: passed

An inclined Venturi meter measures the flow of water through a supply line. The inlet has cross-sectional area A1 = 0.012 m², and the throat has cross-sectional area A2 = 0.006 m². The throat is h = 1.0 m above the inlet. A differential pressure sensor reports that the inlet static pressure exceeds the throat static pressure by dP = 23,310 Pa. Assume steady, incompressible flow with uniform velocity at each section and negligible energy losses. Take the water density as rho = 1000 kg/m³ and gravitational acceleration as g = 9.81 m/s². Determine the volumetric flow rate Q through the meter in m³/s.

Given: A1=0.012, A2=0.006, h=1, dP=23310, rho=1000, g=9.81
Asked for: Q
Answer: Q = 0.03600 m^3/s

- variable_mapping: Cross-sectional area at the meter inlet
- variable_mapping: Cross-sectional area at the meter throat
- variable_mapping: Inlet static pressure minus throat static pressure
- variable_mapping: Water speed at the inlet
- variable_mapping: Water speed at the throat
- variable_mapping: Ratio of inlet area to throat area
- variable_mapping: Part of the measured pressure difference associated with the increase in kinetic energy per unit volume
- condition: The water flows steadily at constant density, with negligible losses and no shaft work between the sections.
- equation: A1*v1 = A2*v2
- equation: dP = rho*(v2**2-v1**2)/2+rho*g*h
- procedure_step: Use continuity to relate the two unknown speeds and Bernoulli's equation to relate their squared difference to the measured pressure difference and elevation rise.
- equation: R = A1/A2
- equation: v2 = R*v1
- procedure_step: Divide the inlet area by the throat area to obtain R = 0.012/0.006 = 2. The throat speed is therefore twice the inlet speed.
- equation: dPk = dP-rho*g*h
- procedure_step: Subtract the pressure equivalent of the elevation rise from the measured pressure difference: dPk = 23310 - 1000*9.81*1 = 13500 Pa.
- simplification: Replace the throat speed by the area ratio times the inlet speed and collect the squared inlet-speed terms to obtain dPk = rho*(R**2-1)*v1**2/2.
- equation: v1 = sqrt(2*dPk/(rho*(R**2-1)))
- procedure_step: Take the positive square root to obtain v1 = sqrt(2*13500/(1000*(2**2-1))) = 3 m/s.
- equation: Q = A1*v1
- procedure_step: Multiply the inlet area by the inlet speed: Q = 0.012*3 = 0.036 m³/s.

### gdp_components intro, gpt-6.2-sol high

Result: passed

Over the year, private businesses spent $46 billion on new equipment and nonresidential structures, and spending on newly built homes was $14 billion. Business inventories were worth $19 billion at the start of the year and $12 billion at the end, with both amounts valued at the same prices. There were no other categories of private domestic investment to count. What was gross private domestic investment (INV) for the year, in billions of dollars?

Given: BUS=46, RES=14, ST_start=19, ST_end=12
Asked for: INV
Answer: INV = 53.00 billion dollars

- variable_mapping: Spending on new business equipment and nonresidential structures
- variable_mapping: Spending on newly built homes
- variable_mapping: Value of inventories at the start of the year
- variable_mapping: Value of inventories at the end of the year
- variable_mapping: Change in the value of inventories during the year
- definition: Count new business equipment and structures, new residential construction, and the change in inventories. An inventory level measures what is on hand at one date; only its change contributes to investment during the year.
- equation: ST_change = ST_end - ST_start
- procedure_step: Subtract the opening inventory value from the closing value: 12 − 19 = −7 billion dollars.
- equation: INV = BUS + RES + ST_change
- procedure_step: Add the two spending categories and the signed inventory change: 46 + 14 + (−7) = 53 billion dollars. Thus INV is 53 billion dollars.

### gdp_components intro, gpt-6.3-astra medium

Result: passed

A country's government reports total annual outlays of T = 240 billion dollars. These outlays consist entirely of purchases of newly produced goods and services and cash transfer payments to households. Cash transfer payments amount to TR = 65 billion dollars. What is the value of government purchases G that should be included in the expenditure calculation of GDP, in billion dollars?

Given: T=240, TR=65
Asked for: G
Answer: G = 175.0 billion dollars

- variable_mapping: Total annual government outlays
- variable_mapping: Government cash transfer payments to households
- definition: Cash payments made without receiving a currently produced good or service in return. They redistribute income rather than directly purchase output.
- condition: Only government spending that purchases newly produced goods and services counts directly toward GDP. Cash transfers to households are excluded.
- equation: T = G + TR
- procedure_step: Identify purchases of newly produced goods and services as the eligible category and exclude cash transfers because the government receives no current output in exchange.
- equation: G = T - TR
- procedure_step: Subtract cash transfers from total government outlays: G = 240 - 65 = 175 billion dollars.

### integration_by_parts standard, gpt-6.2-sol high

Result: passed

Let a = 1, b = 4, and k = 2. Evaluate I = ∫ from a to b of x ln(x + k) dx. Use integration by parts, choosing the additive constant C in v so that the remaining integrand is a polynomial. Give the exact, dimensionless value of I.

Given: a=1, b=4, k=2
Asked for: I
Answer: I = 11.64847524837049

- variable_mapping: Lower limit of integration
- variable_mapping: Upper limit of integration
- variable_mapping: Shift in the logarithm's argument
- condition: The logarithm is defined throughout the interval. Differentiating it gives a reciprocal linear factor, while the factor x has a polynomial antiderivative.
- procedure_step: Set u = log(x+k) and dv = x dx. Then du = dx/(x+k) and v = x**2/2 + C.
- equation: C = -k**2/2
- procedure_step: Require the polynomial v to vanish at x = -k. This makes k**2/2 + C zero, so C = -k**2/2 = -2.
- variable_mapping: Upper endpoint value of u*v minus its lower endpoint value
- variable_mapping: Definite integral of v with respect to u from a to b
- equation: I = B - R
- equation: B = (b**2/2+C)*log(b+k) - (a**2/2+C)*log(a+k)
- procedure_step: Evaluate u*v at b and subtract its value at a. The upper product is 6*log(6), and the lower product is -(3/2)*log(3), so B = 6*log(6) + (3/2)*log(3).
- simplification: The coefficient of dx in v du is (x**2-k**2)/(2*(x+k)). Factor x**2-k**2 as (x+k)*(x-k) and cancel x+k to obtain (x-k)/2.
- equation: R = (b**2-a**2)/4 - k*(b-a)/2
- procedure_step: Integrate (x-k)/2 using x**2/4-k*x/2. Evaluate at b and subtract the value at a to get R = 3/4.
- procedure_step: Subtract R from B. The exact, dimensionless answer is I = 6*log(6) + (3/2)*log(3) - 3/4.

### integration_by_parts standard, gpt-6.3-astra medium

Result: passed

Use integration by parts to evaluate the indefinite integral ∫ x arctan(x) dx. Find the general antiderivative F(x), including the arbitrary constant of integration C. The variable x is real and dimensionless.

Given: 
Asked for: F
Answer: F = (x**2+1)*atan(x)/2-x/2

- condition: The integrand is a product of an algebraic factor and an inverse trigonometric factor. Differentiating the inverse tangent produces a rational function, while the algebraic factor is easy to integrate.
- definition: For a product written as u dv, multiply u by v and subtract the integral of v du, where du is the differential of u and v is an antiderivative of dv.
- procedure_step: Choose u = arctan(x) and dv = x dx.
- definition: For u = arctan(x), du = dx/(1+x²). For dv = x dx, take v = x²/2.
- procedure_step: Differentiate arctan(x) to obtain du = dx/(1+x²), and integrate x to obtain v = x²/2.
- equation: F = x**2*atan(x)/2 - integrate(x**2/(1+x**2), x)/2 + C
- procedure_step: Substitute the selected factors into the integration by parts formula to obtain F = (x²/2)arctan(x) − (1/2)∫ x²/(1+x²) dx + C.
- equation: x**2/(1+x**2) = 1 - 1/(1+x**2)
- procedure_step: Write x² as (1+x²)−1 and divide each term by 1+x². The remaining integrand becomes 1−1/(1+x²).
- equation: integrate(1-1/(1+x**2), x) = x-atan(x)
- equation: F = (x**2+1)*atan(x)/2-x/2+C
- procedure_step: Integrate the difference to obtain x−arctan(x). Substitute it into the transformed integral and distribute the negative one-half: F(x) = (x²/2)arctan(x) − x/2 + arctan(x)/2 + C. Combine the inverse tangent terms to obtain F(x) = ((x²+1)/2)arctan(x) − x/2 + C.

### comparison_tests standard, gpt-6.2-sol high

Result: passed

Let \(k=3\) and \(a_n=\sqrt{n^2+k}-n\) for positive integers \(n\). Use a comparison test to determine whether \(\sum_{n=1}^{\infty}a_n\) converges or diverges. Justify your comparison.

Given: k=3
Asked for: convergence verdict with justification
Answer: The harmonic series diverges, and each a_n is at least the corresponding harmonic term. Therefore the given series diverges by the Direct Comparison Test.

- variable_mapping: Fixed amount added to n squared inside the radical
- condition: For each positive integer n, k is positive, so the square root of n squared plus k is greater than n.
- procedure_step: Multiply the difference by its conjugate divided by that same conjugate. The numerator becomes (n^2+k)-n^2, leaving k/(sqrt(n^2+k)+n).
- definition: The series with terms 1/n diverges because it is a p-series with p equal to 1.
- procedure_step: Choose direct comparison with the harmonic terms b_n = 1/n. To prove divergence, seek a lower bound for a_n by b_n, which can be obtained by bounding the positive denominator of a_n from above.
- procedure_step: Since n^2 is at least 1, n^2+3 is at most 4*n^2. Thus sqrt(n^2+3) is at most 2*n, and the denominator sqrt(n^2+3)+n is at most 3*n. Taking reciprocals reverses the inequality, so a_n is at least 3/(3*n), which is 1/n.
- procedure_step: The harmonic series diverges, and each a_n is at least the corresponding harmonic term. Therefore the given series diverges by the Direct Comparison Test.

### comparison_tests standard, gpt-6.3-astra medium

Result: discarded (cold_solve)

Use a comparison test to determine whether the series sum_{n=1}^infinity (sqrt(n^2 + 1) - n) converges or diverges. Justify your choice of comparison series and your conclusion.

Given: 
Asked for: convergence verdict
Answer: The harmonic series diverges. Since the limiting ratio is 1/2, the Limit Comparison Test shows that the given series also diverges.

- condition: For every integer n >= 1, sqrt(n^2 + 1) > n, so the terms are strictly positive.
- procedure_step: Multiply sqrt(n^2 + 1) - n by its conjugate divided by itself. The numerator simplifies to (n^2 + 1) - n^2 = 1, giving a_n = 1/(sqrt(n^2 + 1) + n).
- definition: For two series with positive terms a_n and b_n, if the limit c of a_n/b_n as n approaches infinity is finite and strictly positive, then both series converge or both diverge.
- procedure_step: Since sqrt(n^2 + 1) + n grows like 2n, the rationalized term behaves like 1/(2n). Choose b_n = 1/n and use the Limit Comparison Test.
- definition: The series sum 1/n^p converges if and only if p > 1. The harmonic series sum 1/n has p = 1 and therefore diverges.
- procedure_step: Form a_n/b_n = n/(sqrt(n^2 + 1) + n). Divide the numerator and denominator by n to obtain 1/(sqrt(1 + 1/n^2) + 1). As n approaches infinity, 1/n^2 approaches zero, so c = 1/(1 + 1) = 1/2.
- condition: The limiting ratio is 1/2, which is strictly positive and finite.
- procedure_step: The harmonic series diverges. Since the limiting ratio is 1/2, the Limit Comparison Test shows that the given series also diverges.

Blind solve: {
  "solution": "For every integer n >= 1, rationalizing gives sqrt(n^2 + 1) - n = 1/(sqrt(n^2 + 1) + n) > 0. Since 1 <= n^2, we have sqrt(n^2 + 1) <= sqrt(2)*n. Taking reciprocals of the positive denominators gives sqrt(n^2 + 1) - n >= 1/((sqrt(2) + 1)*n). The series of these lower bounds diverges because it is a positive constant multiple of the harmonic series sum_{n=1}^infinity 1/n. Thus the original series diverges by the direct comparison test.",
  "answer_value": null,
  "answer_unit": null,
  "answer_expression": null,
  "conclusion": "The series diverges because its terms are bounded below by a positive constant multiple of 1/n."
}

### nominal_vs_real_gdp standard, gpt-6.2-sol high

Result: passed

An economy produces only two final goods: kettles and fans. This year it produces q_k = 120 kettles and q_f = 80 fans. In the base year, a kettle cost p_k_base = 30 dollars and a fan cost p_f_base = 55 dollars. This year, a kettle costs p_k_now = 35 dollars and a fan costs p_f_now = 57 dollars. The GDP deflator is normalized to index_base = 100 in the base year. What is this year's GDP deflator, deflator, in index points?

Given: q_k=120, q_f=80, p_k_base=30, p_f_base=55, p_k_now=35, p_f_now=57, index_base=100
Asked for: deflator
Answer: deflator = 109.5

- variable_mapping: Number of kettles produced this year
- variable_mapping: Number of fans produced this year
- variable_mapping: Base-year price of one kettle
- variable_mapping: Base-year price of one fan
- variable_mapping: Current-year price of one kettle
- variable_mapping: Current-year price of one fan
- variable_mapping: Index value assigned to the base year
- definition: Both measures use the quantities produced this year. Nominal GDP values those quantities at current-year prices; real GDP values them at base-year prices.
- equation: nomGDP = q_k*p_k_now + q_f*p_f_now
- procedure_step: Compute nomGDP as 120 times 35 plus 80 times 57, which gives 8,760 current-year dollars.
- equation: realGDP = q_k*p_k_base + q_f*p_f_base
- procedure_step: Compute realGDP as 120 times 30 plus 80 times 55, which gives 8,000 base-year dollars.
- equation: deflator = (nomGDP/realGDP)*index_base
- procedure_step: Divide 8,760 by 8,000 and multiply by 100. The current-year GDP deflator is 109.5 index points.

### nominal_vs_real_gdp standard, gpt-6.3-astra medium

Result: passed

A country's national accounts report that real GDP (realGDP) was 840 billion dollars in base-year prices. The same year's nominal GDP exceeded real GDP by 126 billion dollars (gap). With the base-year price index set to 100, what was the country's GDP deflator (deflator) for the reported year? Express your answer in index points.

Given: realGDP=840, gap=126
Asked for: deflator
Answer: deflator = 115.0

- variable_mapping: Amount by which nominal GDP exceeds real GDP, in billion dollars
- definition: Nominal GDP values the year's output at current-year prices, while real GDP values the same output at base-year prices. Their ratio therefore measures the price level relative to the base year.
- equation: nomGDP = realGDP + gap
- procedure_step: Add the reported excess of 126 billion dollars to real GDP of 840 billion dollars to obtain nominal GDP of 966 billion dollars.
- equation: deflator = (nomGDP/realGDP)*100
- procedure_step: Divide nominal GDP of 966 billion dollars by real GDP of 840 billion dollars and multiply by 100. The GDP deflator is 115 index points.

### bernoulli_principle intro, gpt-6.2-sol high

Result: passed

A Pitot probe faces upstream in a ventilation duct with cross-sectional area A = 0.180 m². At point 1 in the undisturbed air upstream of the probe, the static gauge pressure is P1 = 120 Pa. At point 2, where the air comes to rest at the probe opening, the gauge pressure is P2 = 360 Pa and the air speed is v2 = 0 m/s. The two points lie on the same streamline at the same elevation, and both pressures use the same gauge reference. The air density is rho = 1.20 kg/m³. Assume steady, incompressible flow with negligible energy loss between the two points and uniform air speed across the undisturbed duct. What is the volumetric flow rate Q through the duct, in m³/s?

Given: A=0.18, P1=120, P2=360, v2=0, rho=1.2
Asked for: Q
Answer: Q = 3.600 m^3/s

- variable_mapping: Static gauge pressure in the undisturbed stream
- variable_mapping: Stagnation gauge pressure at the probe opening
- variable_mapping: Air speed in the undisturbed stream
- variable_mapping: Air speed at the stagnation point
- condition: Flow is steady and incompressible, energy loss between the points is negligible, and the points lie on the same streamline at the same elevation.
- equation: P1 + rho*v1**2/2 = P2 + rho*v2**2/2
- simplification: The kinetic term at point 2 vanishes. The pressure rise P2 - P1 then equals the kinetic energy per unit volume in the undisturbed stream.
- equation: v1 = sqrt(2*(P2 - P1)/rho)
- procedure_step: Subtract 120 Pa from 360 Pa, multiply the difference by 2, divide by 1.20 kg/m³, and take the positive square root to obtain v1 = 20.00 m/s.
- equation: Q = A*v1
- procedure_step: Multiply the duct area by the undisturbed speed: Q = 0.180 m² × 20.00 m/s = 3.60 m³/s.

### bernoulli_principle intro, gpt-6.3-astra medium

Result: passed

A Pitot tube is used to measure the speed of air in a wind tunnel. The static pressure of the moving air is P1 = 101000 Pa. At the forward-facing opening of the tube, the air comes to rest (v2 = 0 m/s), and the measured stagnation pressure is P2 = 101540 Pa. The air density is rho = 1.20 kg/m³. Assume steady, incompressible flow with negligible friction, and that both measurement points are at the same elevation along a streamline. What is the speed v1 of the moving air in m/s?

Given: P1=101000, P2=101540, v2=0, rho=1.2
Asked for: v1
Answer: v1 = 30.00 m/s

- variable_mapping: Static pressure of the moving air
- variable_mapping: Stagnation pressure at the Pitot tube opening
- variable_mapping: Air speed upstream of the Pitot tube
- variable_mapping: Air speed at the stagnation point
- variable_mapping: Dynamic pressure of the moving air
- condition: The flow is steady and incompressible, friction is negligible, and the measurement points lie along the same streamline at equal elevation.
- equation: P1 + rho*v1**2/2 = P2 + rho*v2**2/2
- procedure_step: Apply Bernoulli's principle between the moving air and the stagnation point. The elevation terms cancel because both points are at the same height.
- simplification: The kinetic energy term at the stagnation point vanishes, so the pressure increase equals the upstream dynamic pressure.
- equation: q = P2 - P1
- procedure_step: Subtract the static pressure from the stagnation pressure: q = 101540 - 101000 = 540 Pa.
- equation: v1 = sqrt(2*q/rho)
- procedure_step: Substitute the dynamic pressure and air density into the speed equation: v1 = sqrt(2*540/1.20) = sqrt(900) = 30 m/s. Take the positive root because speed is nonnegative.

### comparison_tests intro, gpt-6.2-sol high

Result: passed

For each positive integer \(n\), let \(a_n=\sqrt{n+d}/n\), where \(d=4\). Use a comparison test to decide whether the series with terms \(a_n\), summed over all positive integers \(n\), converges or diverges. Identify your comparison series and justify the comparison.

Given: d=4
Asked for: convergence verdict
Answer: The series with terms a_n diverges by direct comparison because each a_n is at least as large as the corresponding term of the divergent series with terms b_n.

- variable_mapping: The positive constant added to the index under the square root
- condition: For every positive integer n, both the radicand n+d and the denominator n are positive.
- procedure_step: Use direct comparison. Dropping the positive shift from the radicand suggests a simpler term below the given term.
- definition: A series with terms 1/n^p converges if and only if p is greater than one.
- procedure_step: Take b_n to be sqrt(n)/n, which simplifies to 1/sqrt(n). Its series is a divergent p-series because its exponent p is one-half.
- procedure_step: Since d is positive, n+d is greater than n. Taking square roots preserves the order, and so does dividing by the positive n. Thus a_n is greater than b_n for every positive integer n.
- condition: A series of nonnegative terms diverges if its terms are at least as large as those of a divergent nonnegative series from some index onward.
- procedure_step: The series with terms a_n diverges by direct comparison because each a_n is at least as large as the corresponding term of the divergent series with terms b_n.

### comparison_tests intro, gpt-6.3-astra medium

Result: passed

Use a comparison test to determine whether the infinite series sum_{n=1}^infinity exp(1/n)/n converges or diverges. State your convergence verdict and justify it with a term-by-term inequality.

Given: 
Asked for: convergence verdict
Answer: Since sum 1/n diverges and exp(1/n)/n > 1/n for every n >= 1, the given series diverges by the Direct Comparison Test.

- condition: For every integer n >= 1, both exp(1/n) and n are positive.
- definition: The series sum 1/n diverges because it is a p-series with p = 1.
- procedure_step: Choose the harmonic series with comparison term b_n = 1/n as a candidate lower bound.
- simplification: Since exp(1/n) > exp(0) = 1, dividing by the positive number n gives exp(1/n)/n > 1/n > 0.
- procedure_step: Establish that a_n = exp(1/n)/n > 1/n = b_n > 0 for every n >= 1.
- condition: If the terms of a series are at least as large as the corresponding terms of a divergent nonnegative series, the larger series also diverges.
- procedure_step: Since sum 1/n diverges and exp(1/n)/n > 1/n for every n >= 1, the given series diverges by the Direct Comparison Test.

### gdp_components hard, gpt-6.2-sol high

Result: passed

A statistical agency has to reconstruct a missing imports figure from its annual accounts. All amounts are in billion dollars for the same year. The national accounts report net national product NNP = 816, depreciation DEP = 54, income earned by domestic residents from abroad RIN = 23, and income paid to foreigners ROUT = 37.

Household consumption C = 612 and gross private fixed investment INV_fixed = 133. Private inventories were valued at stock_start = 48 at the beginning of the year and stock_end = 39 at the end, using the same prices, so the difference reflects only a change in the quantity of goods held. Government outlays outlays = 207 consist only of purchases of goods and services and cash transfers transfers = 41. The trade office reports TRADE = 246 for exports plus imports, but neither flow is listed separately.

What was the value of imports M, in billion dollars?

Given: NNP=816, DEP=54, RIN=23, ROUT=37, C=612, INV_fixed=133, stock_start=48, stock_end=39, outlays=207, transfers=41, TRADE=246
Asked for: M
Answer: M = 132.0 billion dollars

- variable_mapping: Gross private fixed investment, excluding changes in inventories
- variable_mapping: Beginning-of-year value of private inventories
- variable_mapping: End-of-year value of private inventories
- variable_mapping: Total government outlays, including purchases and cash transfers
- variable_mapping: Government cash transfers
- variable_mapping: Combined value of exports and imports
- definition: GDP measures production within the country before depreciation. Net national product instead uses the national basis and deducts depreciation.
- condition: Inventory values use the same prices, so their difference measures inventory investment. Cash transfers are not payments for current goods or services.
- equation: INV = INV_fixed + stock_end - stock_start
- equation: G = outlays - transfers
- procedure_step: Add the signed inventory change to fixed investment: 133 + (39 - 48) = 124. Subtract transfers from outlays: 207 - 41 = 166. Thus INV = 124 and G = 166 billion dollars.
- equation: GNP = NNP + DEP
- equation: GDP = GNP - RIN + ROUT
- procedure_step: Add depreciation to NNP to get GNP = 816 + 54 = 870. Remove income residents earned abroad and add back income paid to foreigners: GDP = 870 - 23 + 37 = 884 billion dollars.
- equation: NX = GDP - C - INV - G
- procedure_step: Subtract the three domestic spending components from GDP: NX = 884 - 612 - 124 - 166 = -18 billion dollars.
- equation: TRADE = X + M
- equation: NX = X - M
- equation: M = TRADE - X
- simplification: Substitute for imports in the trade balance to obtain NX = 2*X - TRADE.
- equation: X = (TRADE + NX)/2
- procedure_step: Add the signed trade balance to combined trade and divide by two: X = (246 + (-18))/2 = 114 billion dollars.
- procedure_step: Subtract exports from combined trade: M = 246 - 114 = 132 billion dollars.

### gdp_components hard, gpt-6.3-astra medium

Result: passed

A statistical agency is reconstructing a missing entry in an economy's annual national accounts. All monetary figures are in billions of dollars. The agency reports net national product (NNP) of 920, depreciation (DEP) of 85, income earned by domestic residents from abroad (RIN) of 28, and income paid to foreigners (ROUT) of 43. Household consumption (C) is 670, exports (X) are 160, and imports (M) are 205. Total government outlays (GO) are 240, consisting entirely of purchases of final goods and services and cash transfer payments (TR) of 55. Using the national income accounting identities, determine gross private domestic investment (INV) in billions of dollars.

Given: NNP=920, DEP=85, RIN=28, ROUT=43, C=670, X=160, M=205, GO=240, TR=55
Asked for: INV
Answer: INV = 210.0 billion dollars

- variable_mapping: Total government outlays, including purchases and cash transfers
- variable_mapping: Government cash transfer payments
- procedure_step: Work backward from net national product to gross national product and then to gross domestic product. Use the expenditure breakdown to recover the missing investment component.
- equation: GNP = NNP + DEP
- procedure_step: Add depreciation to net national product: GNP = 920 + 85 = 1005 billion dollars.
- equation: GDP = GNP - RIN + ROUT
- procedure_step: Subtract residents' income earned abroad and add income paid to foreigners: GDP = 1005 - 28 + 43 = 1020 billion dollars.
- condition: Cash transfers redistribute income without purchasing newly produced goods or services, so they are excluded from government purchases in the expenditure accounts.
- equation: G = GO - TR
- procedure_step: Remove cash transfers from total government outlays: G = 240 - 55 = 185 billion dollars.
- equation: NX = X - M
- procedure_step: Subtract imports from exports: NX = 160 - 205 = -45 billion dollars. The negative balance indicates a trade deficit.
- equation: GDP = C + INV + G + NX
- equation: INV = GDP - C - G - NX
- procedure_step: Subtract consumption, government purchases, and signed net exports from GDP: INV = 1020 - 670 - 185 - (-45) = 210 billion dollars.

### bernoulli_principle hard, gpt-6.2-sol high

Result: passed

A liquid of density rho = 1000 kg/m³ flows through a single, unbranched pipe. At section 1, the cross-sectional area is A1 = 0.018 m² and the elevation is h1 = 0 m. A low, narrow section has A2 = 0.006 m² and h2 = 2.00 m. A wider crest section has A3 = 0.009 m² and h3 = 7.00 m. A valve downstream of all three sections varies the flow rate while a controller holds the absolute static pressure at section 1 fixed at an unknown setting. During a calibration run at volumetric flow rate Q_test = 0.036 m³/s, the absolute static pressure at section 3 was P_test3 = 33000 Pa. The controller keeps the same setting after calibration. The operating requirement is that the absolute static pressure at each of sections 2 and 3 be at least P_min = 24000 Pa. Assume steady, incompressible flow with uniform speed at each cross section, negligible energy losses, and no pumps or turbines between the listed sections. Use g = 9.80 m/s². What is the maximum allowable steady volumetric flow rate Q_max, in m³/s, under these two pressure constraints? Report your answer to four significant figures.

Given: rho=1000, A1=0.018, h1=0, A2=0.006, h2=2, A3=0.009, h3=7, Q_test=0.036, P_test3=33000, P_min=24000, g=9.8
Asked for: Q_max
Answer: Q_max = 0.056920997883030828 m^3/s

- condition: Use Bernoulli's equation between section 1 and either downstream section: the flow is steady and incompressible, losses are negligible, and no machinery adds or removes energy between the sections.
- definition: In each run, continuity gives the same volumetric flow rate through all three sections. The speed at each section is that run's flow rate divided by the local cross-sectional area.
- variable_mapping: Volumetric flow rate during calibration
- variable_mapping: Absolute static pressure measured at section 3 during calibration
- variable_mapping: Fixed absolute static pressure at section 1
- equation: P1 = P_test3 + rho*g*(h3 - h1) + rho*((Q_test/A3)**2 - (Q_test/A1)**2)/2
- procedure_step: Evaluate the balance at the calibration flow to obtain P1 = 107600 Pa. The controller holds this pressure fixed for the rest of the analysis.
- variable_mapping: Minimum permitted absolute static pressure at either monitored section
- variable_mapping: Zero-flow pressure at section 2 minus the minimum permitted pressure
- variable_mapping: Zero-flow pressure at section 3 minus the minimum permitted pressure
- equation: P_margin2 = P1 - rho*g*(h2 - h1) - P_min
- equation: P_margin3 = P1 - rho*g*(h3 - h1) - P_min
- procedure_step: Subtract the hydrostatic pressure drop and the pressure floor from the fixed inlet pressure at each elevation. This gives P_margin2 = 64000 Pa and P_margin3 = 15000 Pa.
- condition: Both pressure margins are positive, and both downstream areas are smaller than the inlet area. Each downstream pressure therefore starts above the floor and decreases as the nonnegative flow rate increases. Equality with the floor gives a local upper bound.
- variable_mapping: Pipe flow rate at which section 2 reaches the minimum permitted pressure
- variable_mapping: Pipe flow rate at which section 3 reaches the minimum permitted pressure
- equation: Q_lim2 = sqrt(2*P_margin2/(rho*(1/A2**2 - 1/A1**2)))
- equation: Q_lim3 = sqrt(2*P_margin3/(rho*(1/A3**2 - 1/A1**2)))
- procedure_step: At each section separately, equate the pressure margin to the increase in kinetic energy per unit volume relative to section 1. Take the positive square root. This gives Q_lim2 = 0.072 m³/s and Q_lim3 approximately 0.056920997883030828 m³/s.
- variable_mapping: Maximum volumetric flow rate that meets both pressure constraints
- equation: Q_max = Min(Q_lim2, Q_lim3)
- procedure_step: Select the smaller threshold. Section 3 reaches the pressure floor first even though it is wider than section 2. Thus Q_max = 0.05692 m³/s to four significant figures.

### bernoulli_principle hard, gpt-6.3-astra medium

Result: discarded (numbers)

A water supply pipeline passes over a hill and then through a narrow metering throat. At the inlet, the absolute pressure is maintained at P1 = 126800 Pa, the cross-sectional area is A1 = 0.024 m², and the elevation is h1 = 0 m. At the hill crest, the area is A2 = 0.012 m² and the elevation is h2 = 8.0 m. At the downstream metering throat, the area is A3 = 0.006 m² and the elevation is h3 = 3.5 m. To prevent cavitation, the absolute pressure must remain at or above Pmin = 25000 Pa at both the crest and the throat. Assume steady, incompressible, frictionless flow, uniform velocity at each section, and no branches, pumps or turbines between the three sections. No other section imposes a pressure constraint. Take the water density as rho = 1000 kg/m³ and gravitational acceleration as g = 9.8 m/s². Determine the maximum allowable volumetric flow rate Q in m³/s that satisfies both pressure constraints.

Given: P1=126800, A1=0.024, h1=0, A2=0.012, h2=8, A3=0.006, h3=3.5, Pmin=25000, rho=1000, g=9.8
Asked for: Q
Answer: Q = 0.07200 m^3/s

- condition: The flow is steady, incompressible and frictionless, with no branches or mechanical energy transfers between sections.
- variable_mapping: Minimum permissible absolute pressure at either restricted section
- variable_mapping: Maximum volumetric flow rate permitted by the crest pressure constraint alone
- variable_mapping: Maximum volumetric flow rate permitted by the throat pressure constraint alone
- variable_mapping: Pressure difference available for acceleration from the inlet to the crest at its limiting pressure
- variable_mapping: Pressure difference available for acceleration from the inlet to the throat at its limiting pressure
- definition: The volumetric flow rate is common to all sections, so the speed at each section is the flow rate divided by its area. The decrease in static pressure between sections supplies the increases in gravitational and kinetic energy per unit volume.
- procedure_step: Express each speed as the common flow rate divided by its local area. Both downstream areas are smaller than the inlet area, so the pressure at each downstream section decreases as the flow rate increases. Set each downstream pressure separately to Pmin to find its limiting flow.
- equation: B2 = P1-Pmin-rho*g*(h2-h1)
- procedure_step: Subtract the pressure required for the elevation gain from the allowable pressure drop: B2 = 126800 - 25000 - 1000*9.8*(8-0) = 23400 Pa.
- equation: B2 = rho*Q2**2*(1/A2**2-1/A1**2)/2
- equation: Q2 = sqrt(2*B2/(rho*(1/A2**2-1/A1**2)))
- procedure_step: Equate B2 to the increase in kinetic energy per unit volume, retaining the inlet speed contribution. Isolate the squared flow rate and take its positive square root. This gives Q2 = 0.012*sqrt(62.4), approximately 0.0947924 m³/s.
- equation: B3 = P1-Pmin-rho*g*(h3-h1)
- procedure_step: Account for the throat elevation relative to the inlet: B3 = 126800 - 25000 - 1000*9.8*(3.5-0) = 67500 Pa.
- equation: B3 = rho*Q3**2*(1/A3**2-1/A1**2)/2
- equation: Q3 = sqrt(2*B3/(rho*(1/A3**2-1/A1**2)))
- procedure_step: Solve the inlet-to-throat energy balance for the positive limiting flow. Substitution gives Q3 = 0.006*sqrt(144) = 0.072 m³/s.
- equation: Q = Min(Q2,Q3)
- procedure_step: Compare the two upper bounds. The throat permits 0.072 m³/s, less than the approximately 0.0947924 m³/s permitted by the crest. Therefore the throat controls, and the maximum allowable volumetric flow rate is Q = 0.072 m³/s.

### comparison_tests hard, gpt-6.2-sol high

Result: discarded (cold_solve)

Let \(h=3\). For each positive integer \(n\), let \(d_n=d_{\mathrm{odd}}=2\) when \(n\) is odd and \(d_n=d_{\mathrm{even}}=5\) when \(n\) is even. Define \(a_n=\dfrac{n+h-\sqrt{n(n+2h)}}{d_n}\). Give a convergence verdict for \(\sum_{n=1}^{\infty}a_n\) by making a termwise comparison with a \(p\)-series whose terms you denote by \(b_n\). Then decide whether the ordinary Limit Comparison Test, which requires a finite positive limit of \(a_n/b_n\), applies to your chosen comparison series.

Given: h=3, d_odd=2, d_even=5
Asked for: convergence verdict
Answer: The series with terms 9/(20n) diverges because it is a positive multiple of the harmonic series. The lower bound holds on the entire tail, so the given series diverges by direct comparison.

- variable_mapping: Fixed shift inside and outside the square root
- variable_mapping: Divisor at odd indices
- variable_mapping: Divisor at even indices
- variable_mapping: Divisor selected by the parity of the index
- procedure_step: Rationalize the numerator using the conjugate of the difference.
- procedure_step: Subtracting n(n+2h) from (n+h)^2 leaves h^2. The rewritten term is h^2 divided by the product of d_n and n+h+sqrt(n(n+2h)). Both denominator factors are positive, so every term is positive.
- procedure_step: Choose b_n as 1/n: the conjugate grows linearly in n and d_n takes two fixed positive values. The harmonic series is the divergent p-series with exponent 1, so seek a lower bound by a positive multiple of b_n.
- procedure_step: Since (n+h)^2 exceeds n(n+2h), the square root is less than n+h. For n at least h, the conjugate is therefore at most 4n. Since d_n is at most d_even, the full denominator is at most 4*d_even*n. Thus a_n is at least h^2/(4*d_even) times b_n, or 9/(20n), for n at least h.
- procedure_step: The ratio a_n/b_n is n*a_n. Dividing the conjugate by n gives 1+h/n+sqrt(1+2h/n), which tends to 2. The ratio therefore tends to h^2/(2*d_odd), or 9/4, along odd indices and to h^2/(2*d_even), or 9/10, along even indices. These limits differ, so the ordinary Limit Comparison Test does not apply.
- procedure_step: The series with terms 9/(20n) diverges because it is a positive multiple of the harmonic series. The lower bound holds on the entire tail, so the given series diverges by direct comparison.

Blind solve: {
  "solution": "Choose b_n = 1/n, the p-series with p = 1. Rationalizing gives a_n = 9/[d_n*(n + 3 + sqrt(n*(n + 6)))]. For n >= 1, sqrt(n*(n + 6)) < n + 3 because (n + 3)^2 = n*(n + 6) + 9. Since 0 < d_n <= 5 and 2*n + 6 <= 8*n, we have a_n >= 9/(40*n) = (9/40)*b_n. The harmonic series diverges, so the direct comparison test gives divergence. For limit comparison, a_n/b_n = 9/[d_n*(1 + 3/n + sqrt(1 + 6/n))]. The factor in parentheses tends to 2, so the ratio tends to 9/4 along odd n and 9/10 along even n. These limits differ, so the ordinary Limit Comparison Test does not apply.",
  "answer_value": null,
  "answer_unit": null,
  "answer_expression": null,
  "conclusion": "The series diverges by direct comparison with the harmonic series. The ordinary Limit Comparison Test does not apply because the ratio has different limits along odd and even indices."
}

### comparison_tests hard, gpt-6.3-astra medium

Result: discarded (cold_solve)

Use a comparison test to determine whether the series sum_{n=1}^infinity (n + 1/2 - sqrt(n^2 + n)) converges or diverges. Justify your choice of comparison series and verify the hypotheses of the test you use.

Given: 
Asked for: convergence verdict with justification
Answer: Both a_n and b_n are positive, and their ratio approaches 1/8, which is finite and positive. Since the harmonic series diverges, the given series also diverges by the Limit Comparison Test.

- procedure_step: Observe that n + 1/2 and sqrt(n**2 + n) have the same leading growth. Multiply and divide their difference by the conjugate n + 1/2 + sqrt(n**2 + n).
- simplification: The numerator becomes (n + 1/2)**2 - (n**2 + n) = 1/4. Thus a_n = 1/(4*(n + 1/2 + sqrt(n**2 + n))).
- condition: The rationalized term has a positive numerator and a positive denominator for every n >= 1.
- procedure_step: The rationalized numerator is constant, while both n and sqrt(n**2 + n) grow linearly. Choose b_n = 1/n and use the Limit Comparison Test.
- definition: For eventually positive terms a_n and b_n, if the limit c of a_n/b_n as n approaches infinity is finite and strictly positive, then the two series converge or diverge together.
- simplification: Form a_n/b_n = n/(4*(n + 1/2 + sqrt(n**2 + n))). Dividing the numerator and denominator by n gives 1/(4*(1 + 1/(2*n) + sqrt(1 + 1/n))).
- procedure_step: As n approaches infinity, 1/(2*n) and 1/n approach zero, while sqrt(1 + 1/n) approaches one. Therefore c = 1/(4*(1 + 0 + 1)) = 1/8.
- definition: The series sum 1/n**p converges if and only if p > 1. The harmonic series sum 1/n has p = 1 and diverges.
- procedure_step: Both a_n and b_n are positive, and their ratio approaches 1/8, which is finite and positive. Since the harmonic series diverges, the given series also diverges by the Limit Comparison Test.

Blind solve: {
  "solution": "Let a_n = n + 1/2 - sqrt(n^2 + n). For every integer n >= 1, the conjugate n + 1/2 + sqrt(n^2 + n) is positive. Rationalizing gives a_n = 1/[4(n + 1/2 + sqrt(n^2 + n))]. Since n^2 + n <= (n + 1/2)^2 and both square roots are nonnegative, sqrt(n^2 + n) <= n + 1/2. Thus the conjugate is at most 2n + 1 <= 3n, so a_n >= 1/(12n) > 0 for every n >= 1. This lower bound motivates comparison with the harmonic series: sum_{n=1}^infinity 1/(12n) diverges because it is a positive constant multiple of the harmonic series. Both series have nonnegative terms, and a_n is at least the corresponding term of the divergent comparison series, so the direct comparison test applies.",
  "answer_value": null,
  "answer_unit": null,
  "answer_expression": null,
  "conclusion": "The series diverges by direct comparison with the harmonic series."
}
