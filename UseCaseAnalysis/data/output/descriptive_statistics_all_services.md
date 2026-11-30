# Descriptive statistics (all_services)

Low buffer <= 3 min, vulnerable = wait >= 30 min at the next stop. Generated from analysis.duckdb.

## Coverage

1. The analysis covers 28,919 stops, grouped into 27,734 stations. 23,067 of them have departures on the reference day, and 10,196 (44.2%) offer at least one transfer.
2. On the reference day (09.12.2026) there are 2,510,086 arrivals and 2,496,908 departures on 73,563 departing services (line + direction per station), resulting in 4,665,183 transfer opportunities.

## Transfers

3. 34.1% of all transfers have a buffer of 3 minutes or less; the median buffer is 6 minutes.
4. Of the low-buffer transfers, 6.7% are vulnerable: missing them delays the passenger by at least 30 minutes. That is 2.3% of all transfers (107,153).
5. Roughly 1 in 15 tight transfers is critical for the passenger; the others are backed up by frequent service.
6. Counting only the next departure of the same line, 21.9% of low-buffer transfers would look vulnerable. Taking other lines to the same next stop into account reduces this by 69%.
7. 7.3% of low-buffer transfers go to a service that runs at most hourly in that direction; 4,461 are to the last departure of the day.

## Delay tolerance

8. A 2-minute delay breaks 17.2% of all transfers; 1.2% of all transfers then cost a wait of 30+ minutes.
9. A 3-minute delay breaks 25.8% of all transfers; 1.7% of all transfers then cost a wait of 30+ minutes.
10. A 5-minute delay breaks 42.2% of all transfers; 2.8% of all transfers then cost a wait of 30+ minutes.
11. A 10-minute delay breaks 69.0% of all transfers; 5.1% of all transfers then cost a wait of 30+ minutes.
12. A delay of 2 minutes is enough to break 10% of all transfers.
13. A delay of 3 minutes is enough to break 25% of all transfers.
14. A delay of 7 minutes is enough to break 50% of all transfers.

## Stations

15. 46.0% of all stations with transfers (4,695 of 10,196) have at least one vulnerable transfer.
16. Among the 4,343 stations with at least 10 low-buffer transfers, 24.5% have more than half of them vulnerable, and 10.6% have 90% or more.
17. At the median station 8% of low-buffer transfers are vulnerable; the most exposed 25% of stations reach 50% or more, the most exposed 10% 91% or more.
18. 23.8% of these stations have no vulnerable transfer at all: every tight connection there is backed up by a frequent alternative.

## Concentration

19. Half of all vulnerable transfers in Switzerland happen at just 268 stations (2.6% of stations with transfers).
20. The 1% of stations with the most vulnerable transfers account for 32% of them, the top 10% for 79%.

## Station delay sensitivity

21. At 11.9% of stations, a 3-minute delay would leave at least 10% of transfers with a wait of 30+ minutes (stations with ≥ 20 transfers, n = 7,556).
22. At 19.5% of stations, a 5-minute delay would leave at least 10% of transfers with a wait of 30+ minutes (stations with ≥ 20 transfers, n = 7,556).
23. At 6.6% of stations, a 5-minute delay would leave at least 25% of transfers with a wait of 30+ minutes (stations with ≥ 20 transfers, n = 7,556).
24. At 15.4% of stations, a 10-minute delay would leave at least 25% of transfers with a wait of 30+ minutes (stations with ≥ 20 transfers, n = 7,556).
25. At 10% of stations, a delay of 3 minutes or less is enough to break half of all transfers; at the median station it takes 12 minutes.
26. At 1.9% of stations, a 2-minute delay breaks the majority of transfers.
27. At 17.2% of stations, a 5-minute delay breaks the majority of transfers.
28. If every arrival were 5 minutes late, the average transfer would cost 7.1 extra minutes at the median station, and 24+ extra minutes at the worst 10% of stations.

## Modes

29. Rail → bus transfers: 28.1% have a low buffer; 19.7% of those are vulnerable (n = 267,897).
30. Bus → rail transfers: 26.5% have a low buffer; 26.4% of those are vulnerable (n = 273,282).
31. Rail → rail transfers: 13.1% have a low buffer; 27.7% of those are vulnerable (n = 365,044).
32. Bus → bus transfers: 29.8% have a low buffer; 6.5% of those are vulnerable (n = 2,778,066).

## Station size

33. At small stops (< 50 departures/day) 83.5% of low-buffer transfers are vulnerable, at hubs (1000+ departures/day) only 1.6%.
34. Hubs (122 stations) still account for 11.4% of all vulnerable transfers.
35. Stations with rail service: 15.2% of low-buffer transfers vulnerable; bus/tram-only stops: 4.1%.

## Time of day

36. During the morning peak 5.7% of low-buffer transfers are vulnerable, during the day 6.6%, in the evening 8.2% and at night/early morning 9.4%.
37. A tight transfer at night or early in the morning is 1.4 times as likely to be vulnerable as one during the day.

## Method

38. Looking only at the earliest connection (as CalculateBufferTimes does), 47.0% of transfers look tight; considering every planned connection, 34.1% are.
39. Share of tight transfers that are vulnerable: 9.6% (earliest) vs 6.7% (all planned connections); same-line-only penalty: 24.3% vs 21.9%.

## Rankings

40. Most vulnerable transfers: Wil SG (1,719), Schaffhausen (1,492), Zürich Oerlikon (1,367), Bern (991), St. Gallen (746).
41. Highest vulnerable share (≥ 100 low-buffer transfers): Bütschwil (100%), Dielsdorf (100%), Feldbach (100%), Wilchingen-Hallau (100%), Hüntwangen-Wil (100%).
42. Longest expected extra wait for a 5-minute delay (≥ 100 transfers; sensitive to rare services such as replacement buses): Basel, Brombacherstrasse (67 min), Schwarzenburg (62 min), Basel, Musical Theater (57 min), Scuol-Tarasp, staziun (55 min), Boltigen (55 min).
