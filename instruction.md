A tracing system has recorded a distributed trace as a JSON array of span objects in /app/data/target_trace.json. Each span has these fields:

  span_id          string — unique identifier for this span
  service_name     string — the service that produced this span
  start_time_us    integer — span start time in microseconds
  end_time_us      integer — span end time in microseconds
  parent_span_id   string or absent — span_id of the parent span; absent on the root
  tags             object — optional key/value metadata; may include "span.kind"

Reference examples showing correct analysis output for small traces are in /app/data/examples/. Each subdirectory (ex1/ through ex4/) contains input.json (a span array) and output.json (the correct report for that input). Study these examples to determine the exact algorithm before analyzing the target trace.

Apply that algorithm to /app/data/target_trace.json and write /app/report.json with exactly these fields:

  critical_path_service    string — service_name of the service whose spans on the
                                    critical path have the highest total self-time
  critical_path_duration_ms  integer — sum of self-times of all spans on the critical
                                       path, in milliseconds (floor division of µs by 1000)
  service_self_time_ms     object — keys are every distinct service_name that appears
                                    in the trace; values are integer ms; value is 0 if
                                    that service has no spans on the critical path
  critical_path_span_ids   array of strings — span_ids along the critical path in
                                              order from root to leaf

Tie-breaking rules (apply only when values are equal):
  - When two child spans share the same end_time_us, follow the one whose span_id
    is lexicographically smaller.
  - When two services have the same total self-time_ms, the winner is the one whose
    service_name is lexicographically smaller.

All _ms values are non-negative integers computed as microseconds // 1000 (floor).

Success criteria:
1. /app/report.json exists and contains a valid JSON object.
2. critical_path_service equals the correct service name.
3. critical_path_duration_ms equals the correct integer value.
4. service_self_time_ms contains the correct integer value for every service in the trace.
5. critical_path_span_ids is the correct ordered list of span IDs from root to leaf.

You have 600 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task.
