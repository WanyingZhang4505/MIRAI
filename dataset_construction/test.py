import pandas as pd
import gdelt

news = gdelt.gdelt(version=2)

a = news.Search(['2016 Mar 03'], table='events', coverage=False)
cols = a.columns.tolist()

print(cols)