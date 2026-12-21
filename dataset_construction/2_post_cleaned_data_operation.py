from operator import index
import pandas as pd

data_dir = '../data/kg_tmp/kg_raw_ec.csv'

df = pd.read_csv(data_dir, header=0, dtype={'DATEADDED':str})
df = df.head()

# print(df.head(10))
print(df[['GlobalEventID','DATEADDED']].head(10))

# df.to_csv('../dataset_construction/ec_news_3_month.csv', index=False)