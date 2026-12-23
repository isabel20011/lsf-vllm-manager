# Scale-in, hostgroup, registry GC and YAML test

Stop the old controller and back up desired/state/settings. Preserve the same state path and account. Python 3.8+ required. Install PyYAML from approved offline wheels for YAML use. JSON remains supported without PyYAML.

Update watch.py ConfigMap and restart the router deployment BEFORE enabling scale-in:
```sh
kubectl create configmap lsf-manager-code --from-file=watch.py=manager/watch.py -n test --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deployment/lsf-vllm-router -n test
kubectl rollout status deployment/lsf-vllm-router -n test
```
Keep local router image/settings unchanged. Verify the registry path mounted by watch.py is the same shared directory supplied below. Use a dedicated test service, not production traffic.

```sh
python3 -m py_compile manager/reconcile.py manager/registry_gc.py manager/watch.py
python3 -u manager/reconcile.py --desired ./lsf-controller-test/desired.yaml --state ./lsf-controller-test/state.json --wrapper wrapper/run_vllm.sh --registry-dir ./registry --watch
```
Dry run first, then stop it and add --apply. Registry-dir enables both scale-in and cleanup. Convert existing desired JSON to YAML without changing service names, profile filenames, or env values. Quote YAML env values as strings.

Scale from 1 to 3, then 3 to 2, then 0. Verify state, bjobs, drain marker, backends.json and inference. PEND first; otherwise newest job ID first. RUN waits 60 seconds by default; this is best-effort draining, not proof that router reloaded or all in-flight requests finished. Only controller-owned jobs with matching LSF owner/name are eligible. Disabled services are not scaled in. Manual jobs are not adopted. No force kill. Do not requeue a job selected for scale-in. Use the updated watcher and verify exclusion before production use.

Hostgroup: add `set hostgroup = "YOUR_GROUP"` to a trusted LSF profile and submit using -l. Verify bjobs -l JOBID. Unset/empty preserves scheduler selection.

GC scans every 300 seconds; terminal or explicitly missing records must remain unchanged for 3600 seconds and at least 3 observations. Unknown status is retained. Logs are not deleted. Ledger is state.gc.json next to state. Test with disposable registry records and terminal jobs; do not alter production records. Shared directory must be writable by controller and readable by watcher. GC is best effort and cannot make LSF requeue and filesystem unlink atomic.
