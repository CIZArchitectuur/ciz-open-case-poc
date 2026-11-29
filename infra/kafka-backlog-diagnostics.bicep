param location string = resourceGroup().location
param suffix string = 'cizdev42'
param jobName string
@secure()
param postgresAdminPassword string

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' existing = { name: 'ciz-open-case-dev-cae-vnet' }
resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' existing = { name: 'ciz-open-case-dev-pg-${suffix}' }
resource events 'Microsoft.EventHub/namespaces@2024-01-01' existing = { name: 'ciz-open-case-dev-events-${suffix}' }
resource eventAccess 'Microsoft.EventHub/namespaces/authorizationRules@2024-01-01' existing = {
  name: 'applications'
  parent: events
}

resource check 'Microsoft.App/jobs@2024-03-01' = {
  name: jobName
  location: location
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 150
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      secrets: [
        { name: 'db-password', value: postgresAdminPassword }
        { name: 'kafka-password', value: eventAccess.listKeys().primaryConnectionString }
      ]
    }
    template: {
      containers: [
        {
          name: 'postgres-check'
          image: 'postgres:17-alpine'
          command: ['/bin/sh', '-ec']
          args: [
            'printf "workflow_pending="; psql -XAt -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM workflow_receipts WHERE completed_at IS NULL AND attempts < 12"'
          ]
          env: [
            { name: 'PGHOST', value: '${postgres.name}.postgres.database.azure.com' }
            { name: 'PGDATABASE', value: 'workflow' }
            { name: 'PGUSER', value: 'cizadmin' }
            { name: 'PGPASSWORD', secretRef: 'db-password' }
            { name: 'PGSSLMODE', value: 'require' }
            { name: 'PGCONNECT_TIMEOUT', value: '10' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
        {
          name: 'kafka-check'
          image: 'docker.redpanda.com/redpandadata/redpanda:v25.1.2'
          command: ['/bin/bash', '-ec']
          args: [
            '''
set -o pipefail
rpk topic describe application.submitted --print-partitions 2>/dev/null
rpk group describe workflow-start-submissions --print-commits 2>/dev/null | awk '$1 == "application.submitted" { print "workflow_partition", $2, "committed", $3, "start", $4, "end", $5, "lag", $6; found=1 } END { if (!found) print "workflow_no_committed_offset" }'
'''
          ]
          env: [
            { name: 'RPK_BROKERS', value: '${events.name}.servicebus.windows.net:9093' }
            { name: 'RPK_USER', value: '$ConnectionString' }
            { name: 'RPK_PASS', secretRef: 'kafka-password' }
            { name: 'RPK_SASL_MECHANISM', value: 'PLAIN' }
            { name: 'RPK_TLS_ENABLED', value: 'true' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
    }
  }
}
