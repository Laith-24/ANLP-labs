$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$elasticRoot = Join-Path $projectRoot '.tools/elasticsearch-9.1.1'
if (-not (Test-Path -LiteralPath (Join-Path $elasticRoot 'bin/elasticsearch.bat'))) {
    throw 'Extract the official Elasticsearch 9.1.1 Windows archive to .tools first, or use docker compose up -d.'
}
$env:ES_JAVA_OPTS = '-Xms512m -Xmx512m'
& (Join-Path $elasticRoot 'bin/elasticsearch.bat') '-Ediscovery.type=single-node' '-Expack.security.enabled=false' '-Enetwork.host=127.0.0.1' '-Ehttp.port=9200' '-Enode.name=itmo-lab1' '-Ecluster.routing.allocation.disk.watermark.low=500mb' '-Ecluster.routing.allocation.disk.watermark.high=300mb' '-Ecluster.routing.allocation.disk.watermark.flood_stage=200mb'
