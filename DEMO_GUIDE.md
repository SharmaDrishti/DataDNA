# Guided DataDNA demonstration

Use the PostgreSQL profile to demonstrate WAL and database extensions. The lightweight profile covers the failure and recovery workflow and labels its transactional outbox.

## Duplicate settlement walkthrough

1. Start DataDNA, open **Overview**, and wait for the baseline to finish. Point out the order count, reconciled baseline revenue, and live activity.
2. Choose **Guided demo**, then **Inject duplicate transactions**. Seed 42 samples 3% of the eligible orders over the last 30 days of the baseline.
3. Inspect the timeline for the first capture. The PostgreSQL profile includes the commit LSN and the captured insert count.
4. Review the experimentally verified payment source, the upstream-most anomaly evidence, similar historical incidents, and the estimated simulated exposure.
5. Open **Data Lineage** to trace the payment processor through ETL, the warehouse, financial reporting, BI, and the feature store. Select a node to see stored changes to its output.
6. Return to the demo and generate the preview. Review the repeated settlement record and the value it will return to.
7. Check **I approve this sandbox recovery** and apply the repair. Verify the integrity callout and open the final report.
8. Open **SQL Explorer** to inspect reconciliation and its execution plan. Open **ML Evaluation** to train detectors on clean data and compare them on the holdout. Use **System Monitoring** to inspect the queue and capture transport.

## Verify a CDC interruption

On the dedicated Compose lab, stop only the CDC service with `docker compose stop cdc`. Run a duplicate scenario. Its state remains **Awaiting change** and the WAL checkpoint falls behind. Start the consumer with `docker compose start cdc`. The consumer replays the retained transaction, persists row images, and releases the propagation job. The integration test also verifies UPDATE and DELETE capture.

## Capture working screenshots

With the complete stack running, install the browser extra and Playwright Chromium.

```sh
pip install -e '.[browser]'
python -m playwright install chromium
python -m scripts.browser_demo
```

If the frontend uses a different port, pass its address with `--url`.

The walkthrough passed on the Apple Silicon Compose stack and saved the live captures. GitHub Actions uploads the same files after the browser job. [Overview](docs/screenshots/overview.png) · [Guided recovery](docs/screenshots/recovery.png)
