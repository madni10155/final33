#!/usr/bin/env bash
# Runs once inside the cluster-init container. Safe to run again.
# 1) wait until every server answers  2) start the three replica sets
# 3) wait for each to elect a primary 4) register the two shards with the router
set -e

wait_for() { # host port
  until mongosh --quiet --host "$1" --port "$2" --eval 'db.adminCommand({ping: 1}).ok' >/dev/null 2>&1; do
    echo "  waiting for $1:$2 ..."; sleep 2
  done
}

init_rs() { # name host port [extra settings for the config document]
  mongosh --quiet --host "$2" --port "$3" --eval "
    try { rs.status(); print('replica set $1 is already initiated'); }
    catch (e) { rs.initiate({_id: '$1', $4 members: [{_id: 0, host: '$2:$3'}]}); print('initiated replica set $1'); }"
}

wait_primary() { # host port
  until mongosh --quiet --host "$1" --port "$2" --eval 'db.hello().isWritablePrimary' 2>/dev/null | grep -q true; do
    echo "  waiting for a primary on $1:$2 ..."; sleep 2
  done
}

add_shard() { # replica-set-name host port
  mongosh --quiet --host mongos --port 27017 --eval "
    const have = db.getSiblingDB('config').shards.find().toArray().map(s => s._id);
    if (have.includes('$1')) { print('shard $1 is already added'); }
    else { printjson(sh.addShard('$1/$2:$3')); }"
}

echo "== waiting for the servers"
wait_for configsvr 27019
wait_for shard1 27018
wait_for shard2 27018

echo "== starting the replica sets"
init_rs cfgrs configsvr 27019 "configsvr: true,"
init_rs shard1rs shard1 27018 ""
init_rs shard2rs shard2 27018 ""
wait_primary configsvr 27019
wait_primary shard1 27018
wait_primary shard2 27018

echo "== waiting for the router"
wait_for mongos 27017

echo "== adding the shards"
add_shard shard1rs shard1 27018
add_shard shard2rs shard2 27018

echo "== cluster ready: connect with mongodb://localhost:27017"
