from gc import freeze
import os
import pandas as pd
import json
import sqlite3

# data_dir = '../data/kg_tmp/kg_raw_ec.csv'

# df = pd.read_csv('data/kg_tmp/kg_raw_ec.csv', sep='\t', dtype=str)
# json.dump(df['SOURCEURL'].dropna().unique().tolist()[:10], open('data/text_tmp/ec_urls_small.json', 'w'))

# print(pd.read_json('data/text_tmp/ec_urls_small.json').shape)

urls = json.load(open('data/text_tmp/ec_urls.json'))
urls_count_k = int(len(urls) / 1000) + 1
# print(urls_count_k)

# read successfil /failed url extraction content
def read_all_sql(urls_count_k=urls_count_k):
    for i in range(urls_count_k):
        path = f'data/text_tmp/ec_text_{i+1}.sqlite'
        if not os.path.isfile(path):
            continue
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        tables = pd.read_sql("select name from sqlite_master where type='table'", conn)['name']
        dfs = {t: pd.read_sql(f"select * from {t}", conn) for t in tables}
        conn.close()

        for t, d in dfs.items():
            print(f'第{i+1}块的{t} news', d.shape)

def read_one_sql(i):
    path = f'data/text_tmp/ec_text_{i}.sqlite'
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    tables = pd.read_sql("select name from sqlite_master where type='table'", conn)['name']
    dfs = {t: pd.read_sql(f"select * from {t}", conn) for t in tables}
    conn.close()

    for t, d in dfs.items():
        print(f'第{i}块的{t} news', d.shape)

    return dfs

# dfs = read_one_sql(2)

def read_parquet_parsed(yyyymm:str):
    path = f'/scratch/alicezh/mirai/MIRAI/data/gkg_parsed/{yyyymm}.parquet'
    return pd.read_parquet(path)

def read_parquet_selected():
    path = f'/scratch/alicezh/mirai/MIRAI/data/gkg_selected/gkg_selected.parquet'
    return pd.read_parquet(path)

df = read_parquet_selected()
# print(df.iloc[0].to_string())
print(df.shape)
