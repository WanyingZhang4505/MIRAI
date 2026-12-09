from operator import index
import pandas as pd

data_dir = '../data/kg_tmp/kg_raw.csv'

df = pd.read_csv(data_dir, nrows=100, sep='\t')
df = df[df['EventGeo_CountryCode']=='EC']

df.to_csv('../dataset_construction/ec_news_3_month.csv', index=False)