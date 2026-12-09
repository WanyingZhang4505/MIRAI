from operator import index
import pandas as pd

data_dir = '../dataset_construction/ec_news_3_month.csv'

df = pd.read_csv(data_dir, sep='\t')
print(df.shape)

# df.to_csv('../dataset_construction/ec_news_3_month.csv', index=False)