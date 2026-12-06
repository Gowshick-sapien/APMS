# 03 — Three-Layer Market Simulator, Corporate Actions, and Events Specification

**Parent Index:** `README.md`  
**Schemas Authority:** `01_Data_Schemas_And_Dictionaries.md`  

---

## 1. Deterministic Seeding & Calendar Foundation

### 1.1 Domain-Isolated Derived Sub-Seeds

To prevent edits in one generator domain (e.g., adding a client parameter) from perturbing RNG draws in another (e.g., market price paths), `APMS` derives independent deterministic 64-bit sub-seeds from `ROOT_SEED = 20261203`:

$$
\text{sub seed}(\text{domain}) = \text{int}\left(\text{SHA256}(\text{"20261203:"} + \text{domain})[:16],\; 16\right)
$$

Seven isolated `numpy.random.default_rng(sub_seed)` streams are used: `INSTRUMENT`, `CLIENT`, `PORTFOLIO`, `MARKET_FACTOR`, `IDIOSYNCRATIC`, `EVENT`, and `SCENARIO`.

### 1.2 Business-Day Calendar & Unit Conventions

- **Calendar Mapping:** `sim_session = 0` maps to `2025-01-01`. Each `sim_session = t in 1..500` advances to the next Monday–Friday business date (`2025-01-02` through `2026-12-02`), generating exact `+1` (weekday) and `+3` (Friday-to-Monday) calendar-day increments for `ACT/365F`.
- **Canonical Numerical Units:**
  - All yields, coupon rates, and returns in pricing math are **annual decimals** (`100 bps = 0.01`, `1 bps = 1e-4`).
  - Annual drift converts to per-session drift via $`\Delta_{\text{daily}} = \frac{\Delta_{\text{annual}}}{250}`$.
  - Annual volatility converts to per-session volatility via $`\sigma_{\text{daily}} = \frac{\sigma_{\text{annual}}}{\sqrt{250}}`$.
  - Discrete shock parameters (`delta_bps`) convert via $\Delta = \text{delta bps} \times 10^{-4}$ applied fully on the event session.

---

## 2. Layer A — Factor-Correlated Asset & Yield-Curve Dynamics

### 2.1 Orthogonal Innovations & Correlated Macro Factors

At each session $t \in \lbrace 1, \dots, 500 \rbrace$, the simulator draws a 6-dimensional vector of **orthogonal, independent standard normal innovations** $`\boldsymbol{\varepsilon}_t \sim \mathcal{N}(\mathbf{0}, \mathbf{I}_6)`$ and transforms them using the regime-specific lower-triangular Cholesky factor $`\mathbf{L}_{R_t}`$ (where $`\mathbf{C}_{R_t} = \mathbf{L}_{R_t} \mathbf{L}_{R_t}^T`$) into six **correlated macro factors** $`\mathbf{z}_t`$:

$$
\mathbf{z}_t = \mathbf{L}_{R_t} \boldsymbol{\varepsilon}_t = \begin{bmatrix} z_{\text{rate},t} & z_{\text{slope},t} & z_{\text{spread ig},t} & z_{\text{spread hy},t} & z_{\text{eq},t} & z_{\text{liq},t} \end{bmatrix}^T
$$

### 2.2 Exact Three-Node Sovereign Yield Curve & Interpolation

Macro snapshots store three sovereign curve nodes in annual decimal units (`Session 0` baseline: `policy_rate_pct = 0.0625`, `yield_2y_pct = 0.0660`, `yield_10y_pct = 0.0715`):

1. **Policy Rate ($\tau = 0\text{ y}$):** Evolves by gradual regime drift/noise plus discrete central-bank rate hikes (`EVT-005`, `EVT-008`):

   $$
   y^{(0)}_t = \max\left(0.005,\; y^{(0)}_{t-1} + \frac{\mu_{\text{rate},R_t}}{250} + \frac{\sigma_{\text{rate},R_t}}{\sqrt{250}} z_{\text{rate},t} + \Delta y^{\text{event}}_t\right)
   $$

2. **2-Year Yield ($\tau = 2.0\text{ y}$):**

   $$
   y^{(2)}_t = \max\left(0.005,\; y^{(2)}_{t-1} + \frac{\mu_{\text{rate},R_t}}{250} + \frac{\sigma_{\text{rate},R_t}}{\sqrt{250}} (0.85\, z_{\text{rate},t} + 0.15\, z_{\text{slope},t}) + 0.90\,\Delta y^{\text{event}}_t\right)
   $$

3. **10-Year Yield ($\tau = 10.0\text{ y}$):**

   $$
   y^{(10)}_t = \max\left(0.005,\; y^{(10)}_{t-1} + \frac{\mu_{\text{rate},R_t} + \mu_{\text{slope},R_t}}{250} + \frac{\sigma_{\text{rate},R_t}}{\sqrt{250}} z_{\text{rate},t} + \frac{\sigma_{\text{slope},R_t}}{\sqrt{250}} z_{\text{slope},t} + 0.65\,\Delta y^{\text{event}}_t\right)
   $$

**Piecewise-Linear Tenor Interpolation:** For any cash flow at remaining time $`\tau_k = \frac{\text{CalendarDays}(D_t, D_k)}{365} > 0`$:

$$
y_t(\tau_k) = \begin{cases} y^{(0)}_t + \frac{\tau_k}{2.0}\left(y^{(2)}_t - y^{(0)}_t\right) & 0 < \tau_k \le 2.0 \\ y^{(2)}_t + \frac{\tau_k - 2.0}{8.0}\left(y^{(10)}_t - y^{(2)}_t\right) & 2.0 < \tau_k \le 10.0 \\ y^{(10)}_t & \tau_k > 10.0 \end{cases}
$$

### 2.3 Credit Spreads & Sector / Idiosyncratic Dynamics

- **Scope & Default/Maturity Bypass (`F-10`):** Spread evolution applies **strictly to active, non-matured, non-defaulted corporate debt** ($k \in \lbrace 1..5 \rbrace$; `GOV_BOND` and `CASH` maintain $`s_{i,t} = 0.0`$). Any instrument with `defaulted == true` (`credit_tier == 10`) or `sim_session >= maturity_session` **bypasses** ordinary spread updates and DCF discounting (`credit_spread_bps = 0.0`, `modified_duration = 0.0`, `convexity = 0.0`, `yield_to_maturity = 0.0`).
- **Tier Factor Mapping:** $`z_{\text{cred},i,t} = z_{\text{spread ig},t}`$ for $k \le 4$ (`AAA`–`BBB`), and $`z_{\text{cred},i,t} = z_{\text{spread hy},t}`$ for $k = 5$ (`BB`).
- **Sector Sensitivity Weights:** $`\beta^{\text{sec}}_{S_i}`$: `FINANCE = 1.00`, `TECH = 0.90`, `HEALTHCARE = 0.85`, `ENERGY = 1.15`, `INFRASTRUCTURE = 1.25`.
- **Explicit bps-to-Decimal Spread Conversion (`F-06`):** Table 3.1 states spread drifts $`\mu^{\text{bps}}_{\text{spr},k,R_t}`$ and volatilities $`\sigma^{\text{bps}}_{\text{spr},k,R_t}`$ in annual basis points; converting to annual decimals via $1\text{ bps} = 10^{-4}$ gives:

  $$
  \mu_{\text{spr},k,R_t} = \mu^{\text{bps}}_{\text{spr},k,R_t} \times 10^{-4}, \qquad \sigma_{\text{spr},k,R_t} = \sigma^{\text{bps}}_{\text{spr},k,R_t} \times 10^{-4}
  $$

  $$
  s_{i,t} = \text{clip}\left(s_{i,t-1} + \frac{\mu_{\text{spr},k,R_t}}{250} + \beta^{\text{sec}}_{S_i} \frac{\sigma_{\text{spr},k,R_t}}{\sqrt{250}} z_{\text{cred},i,t} + \frac{\sigma_{\text{idio spr}}}{\sqrt{250}} \eta_{i,t} + \Delta s^{\text{event}}_{i,t},\;\; s^{\min}_k,\;\; 0.25\right)
  $$

  with $`\sigma_{\text{idio spr}} = 0.0012`$ (`12 bps/yr`) and decimal tier floors $`s^{\min}_k = \lbrace 1: 0.0015,\; 2: 0.0035,\; 3: 0.0065,\; 4: 0.0110,\; 5: 0.0240 \rbrace`$.

### 2.4 Instrument Pricing Models (DCF Cash-Flow & ETF Total Return)

1. **Direct Fixed-Income Bonds (`GOV_BOND`, `CORP_BOND` — Deterministic Cash-Flow DCF):**
   For each active (`sim_session < maturity_session`, `not defaulted`) bond $i$ with future cash flows $`\lbrace CF_m \rbrace`$ on calendar dates $`\lbrace D_m > D_t \rbrace`$ ($`\tau_m = \text{CalendarDays}(D_t, D_m) / 365`$, $`r_{m,i,t} = y_t(\tau_m) + s_{i,t}`$):

   $$
   P^{\text{dirty}}_{i,t} = \sum_{m: D_m > D_t} \frac{CF_m}{(1 + r_{m,i,t})^{\tau_m}}, \qquad P^{\text{clean}}_{i,t} = P^{\text{dirty}}_{i,t} - AI_{i,t}
   $$

   Exact analytical modified duration and convexity emerge directly from the cash flows (with zero arbitrary price floors):

   $$
   D^{\text{mod}}_{i,t} = \frac{1}{P^{\text{dirty}}_{i,t}} \sum_{m: D_m > D_t} \frac{\tau_m}{1 + r_{m,i,t}} \cdot \frac{CF_m}{(1 + r_{m,i,t})^{\tau_m}}, \qquad C_{i,t} = \frac{1}{P^{\text{dirty}}_{i,t}} \sum_{m: D_m > D_t} \frac{\tau_m(\tau_m + 1)}{(1 + r_{m,i,t})^2} \cdot \frac{CF_m}{(1 + r_{m,i,t})^{\tau_m}}
   $$

   - **Frozen YTM Numerical Solver (`F-03`):** Implied `yield_to_maturity` $`y^{\text{YTM}}_{i,t}`$ solves $`f(y) = \sum_{m: D_m > D_t} CF_m (1 + y)^{-\tau_m} - P^{\text{dirty}}_{i,t} = 0`$ deterministically using **`scipy.optimize.brentq`** over primary bracket `[0.0001, 1.0000]` with `xtol = 1e-10` and `maxiter = 100`. If endpoints share sign under extreme shocks, dynamically widen once to `[-0.05, 5.00]` before raising `ValidationError`. On/after maturity or default (`dirty_price == 0.0`), `yield_to_maturity = 0.0`.

2. **Money-Market Discount Instruments (`MONEY_MARKET`):**
   Single maturity cash flow $`\text{Par}_i`$ at $`D_{\text{mat},i}`$ discounted using interpolated curve + issuer MM spread:

   $$
   P^{\text{dirty}}_{i,t} = P^{\text{clean}}_{i,t} = \frac{\text{Par}_i}{1 + \left(y_t(\tau_{\text{mat},i}) + s_{i,t}\right)\tau_{\text{mat},i}}, \qquad y^{\text{YTM}}_{i,t} = y_t(\tau_{\text{mat},i}) + s_{i,t}, \qquad D^{\text{mod}}_{i,t} = \frac{\tau_{\text{mat},i}}{1 + y^{\text{YTM}}_{i,t}\tau_{\text{mat},i}}, \qquad C_{i,t} = 0.0
   $$

3. **Perpetual Fixed-Income Bond ETFs (`BOND_ETF` — Positivity-Preserving Model `F-01`):**
   Because Bond ETFs track a constant-maturity target duration $`D_i`$ without individual maturity dates, daily log return combines decimal duration-convexity repricing and yield carry, updating dirty price strictly positively via exponential compounding (zero artificial price floors):

   $$
   \Delta y^{\text{etf}}_{i,t} = \left(y_t(D_i) - y_{t-1}(D_i)\right) + \left(s_{i,t} - s_{i,t-1}\right)
   $$

   $$
   r^{\text{log,etf}}_{i,t} = \frac{y^{\text{YTM}}_{i,t-1}}{250} - D_i\,\Delta y^{\text{etf}}_{i,t} + \frac{1}{2} C_i (\Delta y^{\text{etf}}_{i,t})^2 + \frac{\sigma_{\text{idio etf}}}{\sqrt{250}}\eta_{i,t}, \qquad P^{\text{dirty}}_{i,t} = P^{\text{dirty}}_{i,t-1}\cdot \exp\left(r^{\text{log,etf}}_{i,t}\right)
   $$

   where $`\sigma_{\text{idio etf}} = 0.006`$ (`60 bps/yr`), $`C_i = D_i(D_i + 1) / (1 + y^{\text{YTM}}_{i,t-1})^2`$, $`y^{\text{YTM}}_{i,t} = y_t(D_i) + s_{i,t}`$, and stored arithmetic `daily_return` equals $`\frac{P^{\text{dirty}}_{i,t}}{P^{\text{dirty}}_{i,t-1}} - 1`$.

4. **Cash Equivalents (`CASH`):**
   `INS-CASH-01` (Operating Cash) remains fixed at `1.0000` (`daily_return = 0.0`). `INS-CASH-02` (Overnight Sweep) accrues daily risk-free sweep return $`\frac{0.80 \cdot y^{(0)}_t}{250}`$.

5. **Equity ETFs (`EQUITY_ETF`):**

   $$
   r^{\text{log,eq}}_{i,t} = \frac{\mu_{\text{eq},R_t}}{250} + \beta_i \frac{\sigma_{\text{eq},R_t}}{\sqrt{250}} z_{\text{eq},t} + \frac{\sigma_{\text{idio eq}}}{\sqrt{250}} \eta_{i,t} + r^{\text{event}}_{i,t}, \qquad P^{\text{dirty}}_{i,t} = P^{\text{dirty}}_{i,t-1}\exp\left(r^{\text{log,eq}}_{i,t}\right)
   $$

   with $`\sigma_{\text{idio eq}} = 0.04`$ (`4.0%/yr`), guaranteeing strict price positivity ($P > 0$) under any stress shock, with arithmetic `daily_return` reported as $`\frac{P^{\text{dirty}}_{i,t}}{P^{\text{dirty}}_{i,t-1}} - 1`$.

### 2.5 Dynamic Spread, Stress Index & Liquidity Factor Equations

- **Effective Bid-Ask Spread (bps):**

  $$
  \text{effective spread bps}_{i,t} = \max\left(0.0,\; \text{base spread bps}_i \times \text{liq mult}_{R_t} \times \text{tier stress mult}_{i,R_t} \times \left(1 + 0.35 \cdot \max(0, z_{\text{liq},t})\right) \times \text{event liq mult}_{i,t}\right)
  $$

  where $`\text{tier stress mult}_{i,R_t} = 1.40`$ when `liquidity_tier == TIER_3_LOW` and $`R_t == \text{CREDIT LIQUIDITY STRESS}`$ (producing `2.5 * 1.4 = 3.5x`), and `1.0` otherwise.
- **Dynamic Liquidity Factor ($`h_{i,t} \in [0, 1]`$):**

  $$
  h_{i,t} = \begin{cases} 1.0 & \text{if } \text{asset class}_i = \text{CASH} \\ 0.0 & \text{if } \neg \text{is tradable}_{i,t} \lor \text{defaulted}_{i,t} \\ \max\left(0.05,\; h^{\text{base}}_i - 0.001 \cdot \max(0.0,\; \text{effective spread bps}_{i,t} - \text{base spread bps}_i)\right) & \text{otherwise} \end{cases}
  $$

- **Composite Market Stress Index (`market_stress_index` $\in [0, 1]$):**

  $$
  \text{market stress index}_t = \text{clip}\left(0.45 \cdot \frac{s^{\text{BBB}}_t - 120}{400} + 0.35 \cdot \max\left(0, \frac{\text{vol}^{\text{20d}}_{\text{eq},t} - 0.12}{0.20}\right) + 0.20 \cdot \frac{\text{liq mult}_{R_t} - 1.0}{2.0},\; 0.0,\; 1.0\right)
  $$

---

## 3. Layer B — Exact Numerical Parameters & Verified Positive-Definite Correlation Matrices

### 3.1 Exact Regime Parameter Table

*(Drifts and volatilities stated as explicit annual values before `/250` and `/sqrt(250)` daily conversion; spreads in annual bps.)*

| Regime | Sessions | Eq Drift $`\mu_{\text{eq}}`$ | Eq Vol $`\sigma_{\text{eq}}`$ | Rate Drift $`\mu_{\text{rate}}`$ | Rate Vol $`\sigma_{\text{rate}}`$ | Slope Drift $`\mu_{\text{slope}}`$ | Slope Vol $`\sigma_{\text{slope}}`$ | IG Spread Drift / Vol (bps/yr) | HY Spread Drift / Vol (bps/yr) | Spread Mult | `liq_mult` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1. `NORMAL` | `1–110` | `+0.08` | `0.12` | `+0.0000` | `0.0045` | `+0.0000` | `0.0030` | `0` / `20` | `0` / `45` | `1.0x` | `1.0x` |
| 2. `BULLISH` | `111–210` | `+0.18` | `0.14` | `-0.0025` | `0.0040` | `+0.0010` | `0.0025` | `-25` / `18` | `-60` / `40` | `0.8x` | `0.85x` |
| 3. `HIGH_INFLATION_RATE_HIKE` | `211–310` | `-0.04` | `0.18` | `+0.0180` | `0.0085` | `-0.0040` | `0.0045` | `+35` / `35` | `+75` / `70` | `1.4x` | `1.3x` |
| 4. `CREDIT_LIQUIDITY_STRESS` | `311–410` | `-0.16` | `0.26` | `+0.0025` | `0.0090` | `+0.0050` | `0.0050` | `+120` / `65` | `+280` / `140` | `2.6x` | `2.5x` (`TIER_3`: `3.5x`) |
| 5. `RECOVERY` | `411–500` | `+0.14` | `0.16` | `-0.0050` | `0.0055` | `+0.0015` | `0.0035` | `-55` / `28` | `-120` / `65` | `1.2x` | `1.15x` |

### 3.2 Exact Verified Positive-Definite $6 \times 6$ Correlation Matrices $`\mathbf{C}_{R}`$

Factor ordering across rows and columns: `[z_rate, z_slope, z_spread_ig, z_spread_hy, z_eq, z_liq]`. Every matrix is symmetric, unit-diagonal, and strictly positive definite (`min_eig > 0.11`):

- **Regime 1 (`NORMAL`, $`\lambda_{\min} = 0.2210`$):**

  $$
  \mathbf{C}_{\text{NORMAL}} = \begin{bmatrix} 1.00 & -0.25 & 0.10 & 0.05 & -0.10 & 0.05 \\ -0.25 & 1.00 & -0.10 & -0.10 & 0.15 & -0.05 \\ 0.10 & -0.10 & 1.00 & 0.75 & -0.45 & 0.55 \\ 0.05 & -0.10 & 0.75 & 1.00 & -0.55 & 0.65 \\ -0.10 & 0.15 & -0.45 & -0.55 & 1.00 & -0.40 \\ 0.05 & -0.05 & 0.55 & 0.65 & -0.40 & 1.00 \end{bmatrix}
  $$

- **Regime 2 (`BULLISH`, $`\lambda_{\min} = 0.2585`$):**

  $$
  \mathbf{C}_{\text{BULLISH}} = \begin{bmatrix} 1.00 & -0.15 & -0.05 & -0.10 & 0.10 & -0.05 \\ -0.15 & 1.00 & -0.15 & -0.15 & 0.20 & -0.10 \\ -0.05 & -0.15 & 1.00 & 0.70 & -0.40 & 0.45 \\ -0.10 & -0.15 & 0.70 & 1.00 & -0.50 & 0.60 \\ 0.10 & 0.20 & -0.40 & -0.50 & 1.00 & -0.35 \\ -0.05 & -0.10 & 0.45 & 0.60 & -0.35 & 1.00 \end{bmatrix}
  $$

- **Regime 3 (`HIGH_INFLATION_RATE_HIKE`, $`\lambda_{\min} = 0.1919`$):**

  $$
  \mathbf{C}_{\text{INFLATION}} = \begin{bmatrix} 1.00 & -0.30 & 0.30 & 0.35 & -0.35 & 0.25 \\ -0.30 & 1.00 & -0.10 & -0.15 & 0.15 & -0.10 \\ 0.30 & -0.10 & 1.00 & 0.78 & -0.55 & 0.60 \\ 0.35 & -0.15 & 0.78 & 1.00 & -0.62 & 0.70 \\ -0.35 & 0.15 & -0.55 & -0.62 & 1.00 & -0.45 \\ 0.25 & -0.10 & 0.60 & 0.70 & -0.45 & 1.00 \end{bmatrix}
  $$

- **Regime 4 (`CREDIT_LIQUIDITY_STRESS`, $`\lambda_{\min} = 0.1195`$):**

  $$
  \mathbf{C}_{\text{STRESS}} = \begin{bmatrix} 1.00 & 0.15 & 0.20 & 0.25 & -0.25 & 0.20 \\ 0.15 & 1.00 & -0.15 & -0.20 & 0.20 & -0.15 \\ 0.20 & -0.15 & 1.00 & 0.85 & -0.65 & 0.75 \\ 0.25 & -0.20 & 0.85 & 1.00 & -0.75 & 0.82 \\ -0.25 & 0.20 & -0.65 & -0.75 & 1.00 & -0.65 \\ 0.20 & -0.15 & 0.75 & 0.82 & -0.65 & 1.00 \end{bmatrix}
  $$

- **Regime 5 (`RECOVERY`, $`\lambda_{\min} = 0.2461`$):**

  $$
  \mathbf{C}_{\text{RECOVERY}} = \begin{bmatrix} 1.00 & -0.20 & 0.00 & -0.05 & 0.05 & 0.00 \\ -0.20 & 1.00 & -0.15 & -0.15 & 0.20 & -0.10 \\ 0.00 & -0.15 & 1.00 & 0.72 & -0.45 & 0.50 \\ -0.05 & -0.15 & 0.72 & 1.00 & -0.55 & 0.62 \\ 0.05 & 0.20 & -0.45 & -0.55 & 1.00 & -0.40 \\ 0.00 & -0.10 & 0.50 & 0.62 & -0.40 & 1.00 \end{bmatrix}
  $$

---

## 4. Financial Accounting and Corporate Actions Specification

### 4.1 Reconciled `ACT/365F` Coupon Accrual & Schedule-Driven Payment Sequence (`F-08`, `F-09`)

Coupon payments are **schedule-driven corporate actions** determined from `instruments.coupon_sessions` and persisted in `instrument_quotes.coupon_cash_paid` (not duplicated inside `market_events_v1.json`). On any session $t$ (business calendar date $`D_t`$):
1. Pre-payment accrual uses actual calendar days elapsed since the prior coupon date $`D_{\text{last},i}`$: `AI = Par * coupon_rate * CalendarDays(D_last, D_t) / 365`.
2. **If $`t \in \text{coupon sessions}_i`$ (and not defaulted/matured prior to $t$):**
   - Step A: `CouponCash_{i,t} = Par_i * coupon_rate_i * CalendarDays(D_last, D_t) / 365` (exact `ACT/365F` period cash matching DCF schedule $`CF_m`$).
   - Step B: Credit `Q_{c,i,t} * CouponCash_{i,t}` to `portfolio.cash_balance` for every holding client $c$.
   - Step C: Update `D_last = D_t` so end-of-session accrued interest resets identically to `0.0`.
   - Step D: Recompute end-of-session DCF `dirty_price` over strictly future cash flows ($`D_m > D_t`$).
   - Step E: Verify universal total-return and NAV invariance (`CashFlowPaid = CouponCash`):

     $$
     r^{\text{total}}_{i,t} = \frac{P^{\text{dirty}}_{i,t} - P^{\text{dirty}}_{i,t-1} + \text{CashFlowPaid}_{i,t}}{P^{\text{dirty}}_{i,t-1}}, \qquad NAV_{c,\text{after}} = NAV_{c,\text{before}} + Q_{c,i} \cdot \left(P^{\text{dirty}}_{i,t} - P^{\text{dirty}}_{i,t-1} + \text{CashFlowPaid}_{i,t}\right)
     $$

### 4.2 Bond Maturity Redemption (`BOND_MATURITY`, `F-02`)

When $`t = \text{maturity session}_i`$:
1. Credit any final period `ACT/365F` coupon (`coupon_cash_paid`) plus principal redemption (`principal_or_recovery_paid = Par_i`) to `portfolio.cash_balance` (`CashFlowPaid = Par_i + final_coupon`).
2. Remove holding from `portfolio.holdings` (`Q_{c,i,t} <- 0`) and record signed realized P&L `Q_{c,i,t} * (Par_i - cost_basis_dirty_price)`.
3. Mark instrument quote on $t$ and thereafter with `is_tradable = false`, `clean_price = 0.0`, `accrued_interest = 0.0`, `dirty_price = 0.0`, `liquidity_factor = 0.0`, `credit_spread_bps = 0.0`, `modified_duration = 0.0`, `convexity = 0.0`, `yield_to_maturity = 0.0`; universal return on $t$ equals `(0.0 - P_dirty_{t-1} + Par_i + final_coupon) / P_dirty_{t-1}`.

### 4.3 Immediate Deterministic Default Recovery Settlement (`ISSUER_DEFAULT`, `F-07`, `F-10`)

On default event (`EVT-015` at Session `365`, `recovery_rate = 0.45`):
1. Identify all clients holding defaulted instrument $i$ (`CLT-038`, `CLT-041`).
2. Compute recovery proceeds: `RecoveryCash = Q_{c,i,t} * 0.45 * Par_i` (`principal_or_recovery_paid = 0.45 * Par_i`, `CashFlowPaid = 0.45 * Par_i`).
3. Credit `RecoveryCash` to `portfolio.cash_balance`, remove holding units (`Q_{c,i,t} <- 0`), and record **signed realized P&L**:

   $$
   \text{realized pnl} = Q_{c,i,t} \times \left(0.45 \cdot \text{Par}_i - \text{cost basis dirty price}\right)
   $$

   (where negative values represent realized losses; positive loss magnitude is `max(0.0, -realized_pnl)`).
4. Set `defaulted = true`, `credit_rating = "D"`, `credit_tier = 10`, `is_tradable = false`, `clean_price = 0.0`, `dirty_price = 0.0`, `default_recovery_ref_price = 450.0`, `liquidity_factor = 0.0`, and bypass ordinary spread/DCF loops (`credit_spread_bps = 0.0`, `modified_duration = 0.0`, `convexity = 0.0`, `yield_to_maturity = 0.0`). Universal return on session `365` equals `(0.0 - P_dirty_{t-1} + 0.45 * Par_i) / P_dirty_{t-1}`, and zero double-counting occurs.

### 4.4 Stale Quote Price-Freezing Mechanics (`STALE_QUOTE_ANOMALY`)

When `EVT-002` (`Session 175`) or `EVT-016` (`Session 385`) marks instrument $i$ stale:
- `is_stale = true`, `clean_price`, `accrued_interest`, and `dirty_price` **freeze** at session $t-1$'s values (no fresh simulated quote is fabricated), `quote_as_of_session` remains $t-1$, and `quote_age_sessions` increments to $t - (t-1) = 1$.
- Once `STALE_QUOTE_CLEARED` occurs at $t+1$, the quote resumes DCF/factor valuation and resets `is_stale = false`, `quote_as_of_session = t+1`, `quote_age_sessions = 0`.

---

## 5. Layer C — Complete 17-Event Catalog & 14-Step Session Chronology

### 5.1 Pre-Registered Discrete Event Catalog (`EVT-001`–`EVT-017`)

| Event ID | Session | Event Type | Target Scope & ID | Exact Parameters & Field Propagation |
| :--- | :---: | :--- | :--- | :--- |
| `EVT-001` | `120` | `BOND_MATURITY` | `INSTRUMENT`: `INS-MM-01` | `par_value = 1000.0`; matures to cash; `is_tradable = false` |
| `EVT-002` | `175` | `STALE_QUOTE_ANOMALY` | `INSTRUMENT`: `INS-CORP-06` | `is_stale = true`, `quote_as_of_session = 174`, `quote_age_sessions = 1` |
| `EVT-003` | `176` | `STALE_QUOTE_CLEARED` | `INSTRUMENT`: `INS-CORP-06` | `is_stale = false`, `quote_as_of_session = 176`, `quote_age_sessions = 0` |
| `EVT-004` | `180` | `MANDATE_UPDATE` | `CLIENT`: `CLT-025` | Activates `mandate_version = 2` (`max_equity_exposure: 0.40 -> 0.30`) |
| `EVT-005` | `215` | `RATE_HIKE` | `MACRO`: `ALL_RATES` | `delta_bps = +75` (`+0.0075` on `policy_rate`, `+0.00675` on `2Y`, `+0.004875` on `10Y`) |
| `EVT-006` | `240` | `BOND_MATURITY` | `INSTRUMENT`: `INS-GOV-01` | `par_value = 1000.0`; matures to cash; `is_tradable = false` |
| `EVT-007` | `245` | `CREDIT_DOWNGRADE` | `ISSUER`: `ISS-FIN-B` (`INS-CORP-04`, `INS-CORP-07`) | 1-notch downgrade (`INS-CORP-04`: `AA->A` `2->3`; `INS-CORP-07`: `A->BBB` `3->4`), `+45 bps` OAS jump |
| `EVT-008` | `265` | `RATE_HIKE` | `MACRO`: `ALL_RATES` | `delta_bps = +50` (`+0.0050` on `policy_rate`, `+0.0045` on `2Y`, `+0.00325` on `10Y`) |
| `EVT-009` | `300` | `MANDATE_UPDATE` | `CLIENT`: `CLT-015` | Activates `mandate_version = 2` (`max_duration: 5.0 -> 3.5`, `min_liquidity_ratio: 0.12 -> 0.22`) |
| `EVT-010` | `320` | `CREDIT_DOWNGRADE` | `ISSUER`: `ISS-ENG-B` (`INS-CORP-08..09`) | Fallen-angel downgrade `BBB -> BB` (`tier 4 -> 5`), `+220 bps` spread, `liq_mult` bump `1.5x` |
| `EVT-011` | `330` | `SECTOR_SHOCK` | `SECTOR`: `INFRASTRUCTURE`, `ENERGY` | `+140 bps` credit spread shock across all corporate bonds in target sectors |
| `EVT-012` | `340` | `TRADING_SUSPENSION` | `INSTRUMENT`: `INS-CORP-10` | `is_tradable = false`, `liquidity_factor = 0.0` (Sessions `340–342`) |
| `EVT-013` | `343` | `SUSPENSION_LIFTED` | `INSTRUMENT`: `INS-CORP-10` | `is_tradable = true`; dynamic `liquidity_factor` restored |
| `EVT-014` | `360` | `BOND_MATURITY` | `INSTRUMENT`: `INS-CORP-01` | `par_value = 1000.0`; matures to cash; `is_tradable = false` |
| `EVT-015` | `365` | `ISSUER_DEFAULT` | `ISSUER`: `ISS-INF-B` (`INS-CORP-14`) | `BB -> D` (`tier 10`), `recovery_rate = 0.45`, immediate cash settlement, `is_tradable = false` |
| `EVT-016` | `385` | `STALE_QUOTE_ANOMALY` | `INSTRUMENT`: `INS-CORP-12` | `is_stale = true`, `quote_as_of_session = 384`, `quote_age_sessions = 1` (held-out split) |
| `EVT-017` | `386` | `STALE_QUOTE_CLEARED` | `INSTRUMENT`: `INS-CORP-12` | `is_stale = false`, `quote_as_of_session = 386`, `quote_age_sessions = 0` |

### 5.2 Frozen 14-Step Deterministic Session Chronology

Every trading session $t \in \lbrace 1, \dots, 500 \rbrace$ executes in this exact invariant sequence:

| Step | Operation |
| :---: | :--- |
| 1 | Advance `SimulationClock` to session $t$ and business calendar date $`D_t`$. |
| 2 | Load session $t-1$ macro curve, spreads, ratings, and committed portfolio states. |
| 3 | Apply pre-market discrete state changes (`CREDIT_DOWNGRADE`, `TRADING_SUSPENSION`, `SUSPENSION_LIFTED`, `SECTOR_SHOCK`, `STALE_QUOTE_*`). |
| 4 | Generate regime-specific Cholesky macro factors $`\mathbf{z}_t = \mathbf{L}_{R_t}\boldsymbol{\varepsilon}_t`$ and apply gradual drift/vol + discrete `RATE_HIKE` shocks. |
| 5 | Compute yield curve nodes (`policy_rate`, `yield_2y`, `yield_10y`), spreads, DCF bond prices, ETF prices, effective spreads, and `liquidity_factor` $`h_{i,t}`$ (freezing stale quotes). |
| 6 | Settle scheduled `COUPON_PAYMENT`, `BOND_MATURITY`, and `ISSUER_DEFAULT` recovery cash flows into client cash balances and clear matured/defaulted units. |
| 7 | Activate any `MANDATE_UPDATE` (`mandate_version`) effective on session $t$ so decisions reflect active mandates. |
| 8 | Revalue all 50 portfolios deterministically using session $t$ `dirty_price` and `cash_balance` (`NAV`). |
| 9 | Recompute per-client allocations, single-issuer/sector exposures, modified duration, `HHI`, historical drawdown, and dynamic Liquidity-Adjusted Reserve $`L_{c,t}`$. |
| 10 | Evaluate deterministic triggers (`T1`–`T8`, including `T8` Drawdown Tolerance Defense at `DD_{c,t} >= 0.85 * max_drawdown_tolerance`) for each of the 50 clients (emitting `PORTFOLIO_REVIEW_REQUIRED` for triggered accounts). |
| 11 | Execute bounded `LangGraph` + `PCAP v1.0` deliberation for triggered accounts (`Level 1` / `Level 2`). |
| 12 | Run independent `CounterfactualEvaluator` and deterministic `ComplianceEngine` (`POL-001`–`POL-012`) over `ProofCarryingTrade` packages. |
| 13 | Execute `APPROVED` trades atomically via `ExecutionSimulator`, incrementing `portfolio_version` and committing to PostgreSQL + transactional outbox. |
| 14 | Verify post-trade `NAV` & cash conservation invariants and persist final session snapshots + hash-chained `audit_ledger` records. |
