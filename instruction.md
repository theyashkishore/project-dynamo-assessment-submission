# Access log summary

An Apache-style access log is at `/app/access.log`. Parse it and write a JSON
report to `/app/report.json` with exactly these three keys:

```json
{
  "total_requests": <integer: total number of request lines>,
  "unique_ips":     <integer: number of distinct client IP addresses>,
  "top_path":       <string: the URL path that received the most requests>
}
```

## Success criteria

1. `/app/report.json` exists and contains valid JSON.
2. `total_requests` is the correct integer count of all request lines in the log.
3. `unique_ips` is the correct integer count of distinct client IP addresses.
4. `top_path` is the URL path string with the highest request count.
