"""Application calendars use a selected IANA zone; stored instants remain UTC."""
import datetime as dt
from zoneinfo import ZoneInfo, available_timezones

DEFAULT='Asia/Kolkata'

def checked(value):
    if not isinstance(value,str) or value not in available_timezones():
        raise ValueError('Choose a valid IANA timezone')
    return value

def zone(desk):
    return ZoneInfo(desk.get_setting('timezone',DEFAULT))

def summary(desk,period,start_date=None,end_date=None):
    tz=zone(desk);today=dt.datetime.now(tz).date()
    yesterday=today-dt.timedelta(days=1)
    starts={'day':today,'yesterday':yesterday,'last7':today-dt.timedelta(days=6),'last30':today-dt.timedelta(days=29),'week':today-dt.timedelta(days=today.weekday()),'month':today.replace(day=1),'year':today.replace(month=1,day=1)}
    finish=yesterday if period=='yesterday' else today
    if period=='custom':
        try:
            start=dt.date.fromisoformat(start_date or '')
            finish=dt.date.fromisoformat(end_date or '')
        except (ValueError,TypeError):raise ValueError('Choose valid start and end dates (YYYY-MM-DD)') from None
        if start.year<1970:raise ValueError('Start date must be 1970 or later')
        if start>finish:raise ValueError('Start date must not be after end date')
        if finish>today:raise ValueError('End date must not be in the future')
    elif period in starts:start=starts[period]
    else:raise ValueError('Choose a supported usage period')
    since=start.isoformat();end=finish.isoformat()
    granularity='hour' if start==finish else 'month' if period=='year' or (finish-start).days>93 else 'day'
    # Old releases stored hourly UTC buckets. New samples use UTC minutes so
    # half/quarter-hour zone boundaries are correct without per-packet rows.
    def local(value):
        return dt.datetime.fromisoformat(value).replace(tzinfo=dt.timezone.utc).astimezone(tz).strftime('%Y-%m-%dT%H')
    lower=(dt.datetime.combine(start,dt.time(),tzinfo=tz).astimezone(dt.timezone.utc)-dt.timedelta(hours=1)).strftime('%Y-%m-%dT%H')
    upper=dt.datetime.combine(finish+dt.timedelta(days=1),dt.time(),tzinfo=tz).astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M')
    with desk.lock:
        desk.flush_usage(force=True)
        raw_rows=desk.rows('SELECT hour,domain,bytes,uploaded FROM usage_hourly WHERE hour>=? AND hour<?',(lower,upper))
    domain_totals={}
    values={}
    length={'hour':13,'month':7,'day':10}[granularity]
    for row in raw_rows:
        loc=local(row['hour'])
        if not (since<=loc[:10]<=end):continue
        down=row['bytes'] or 0;up=row['uploaded'] or 0
        dom=row['domain']
        d_acc=domain_totals.get(dom)
        if d_acc is None:domain_totals[dom]={'domain':dom,'bytes':down,'uploaded':up}
        else:d_acc['bytes']+=down;d_acc['uploaded']+=up
        lbl=loc[:length]
        p_acc=values.get(lbl)
        if p_acc is None:values[lbl]={'label':lbl,'bytes':down,'uploaded':up}
        else:p_acc['bytes']+=down;p_acc['uploaded']+=up
    domains=sorted(domain_totals.values(),key=lambda r:r['bytes'],reverse=True)
    if granularity=='hour':labels=[since+f'T{h:02}' for h in range(24)]
    elif granularity=='month':
        labels=[];cursor=start.replace(day=1)
        last=finish.replace(month=12,day=1) if period=='year' else finish
        while cursor<=last:
            labels.append(cursor.strftime('%Y-%m'))
            if cursor.year==9999 and cursor.month==12:break
            cursor=(cursor.replace(day=28)+dt.timedelta(days=4)).replace(day=1)
    else:labels=[(start+dt.timedelta(days=n)).isoformat() for n in range((finish-start).days+1)]
    values={r['label']:r for r in points}
    return {'period':period,'timezone':str(tz),'since':since,'until':end,'granularity':granularity,'domains':domains,
        'total':sum(r['bytes'] for r in domains),'uploaded':sum(r['uploaded'] for r in domains),
        'series':[{'label':k,'bytes':values.get(k,{}).get('bytes',0),'uploaded':values.get(k,{}).get('uploaded',0)} for k in labels],
        'note':'Transferred payload only; existing files and torrent verification are excluded. Retransfers count again. Browser traffic/protocol overhead excluded. Older hourly samples are assigned by bucket start; previous missing or incorrect measurements cannot be reconstructed.'}
