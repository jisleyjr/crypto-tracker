import sys
import mysql.connector
from operator import delitem
from mysql.connector import errorcode
from decimal import *
from helpers import get_coins, get_context

def update_position(position_id, remaining_qty, cnx):
    query = ("UPDATE positions SET `Remaining_Qty` = %s WHERE Id = %s ")
    
    cursor = cnx.cursor(buffered=True)
    cursor.execute(query, (remaining_qty, position_id))

    return cursor.rowcount

def insert_position_sales(position_id, position_order_id, sale_id, sale_order_id, qty, cnx):
    cursor = cnx.cursor(buffered=True)

    query = ("INSERT INTO position_sales "
            "(Position_Id, Position_Order_Id, Sale_Id, Sale_Order_Id, Qty) "
            "VALUES (%s, %s, %s, %s, %s)")
    
    cursor.execute(query, (position_id, position_order_id, sale_id, sale_order_id, qty))

    cursor.close()

def mark_sale_as_processed(sale_id, cnx):
    query = ("UPDATE sales SET Processed = %s WHERE Id = %s ")

    cursor = cnx.cursor(buffered=True)
    cursor.execute(query, (1, sale_id))

    return cursor.rowcount

def get_unprocessed_sales(coin, cnx):
    sales = []
    cursor = cnx.cursor(buffered=True)

    print("Select unprocessed sales")
    query = ("SELECT Id, Order_Id, Order_Date, Qty "
        "FROM sales "
        "WHERE Coin = %s AND Processed = 0 "
        "ORDER BY Order_Date ASC, Id ASC")

    cursor.execute(query, (coin,))

    for (sale_id, sale_order_id, sell_date, qty) in cursor:
        sales.append((sale_id, sale_order_id, sell_date, qty))

    cursor.close()

    return sales

def get_candidate_positions(coin, sell_date, cnx):
    positions = []
    cursor = cnx.cursor(buffered=True)

    query = ("SELECT Id, Order_Id, Order_Date, Remaining_Qty "
        "FROM positions "
        "WHERE Coin = %s AND Remaining_Qty > 0 AND Order_Date <= %s "
        "ORDER BY Order_Date ASC, Id ASC")

    cursor.execute(query, (coin, sell_date))

    for (position_id, position_order_id, buy_date, remaining_qty) in cursor:
        positions.append((position_id, position_order_id, buy_date, remaining_qty))

    cursor.close()

    return positions

def unpack(sale):
    return sale[0], sale[1], sale[2], sale[3]

def main():
    cnx = None
    try:
        getcontext().prec = 10

        cnx = get_context()
        
        coins = get_coins(cnx)

        # Loop through these coins
        for coin in coins:
            print(coin)

            # Get unprocessed sales
            sales = get_unprocessed_sales(coin, cnx)

            # Loop through the orders and if not in the sales table insert it
            # sale_id, sell_date, qty
            i = 0

            #for (sale_id, sell_date, qty) in sales:
            while i < len(sales):
                sale_id, sale_order_id, sell_date, qty = unpack(sales[i])

                print("") # Print blank line
                print(f'Sale_Id: {sale_id} Order_Id: {sale_order_id} Sell_Date: {sell_date} Qty: {qty:.3f}')

                print("Find possible buy order")
                candidate_positions = get_candidate_positions(coin, sell_date, cnx)

                carry_over_qty = 0.000000

                for (position_id, position_order_id, buy_date, remaining_qty) in candidate_positions:                
                    dec_remaining_qty = Decimal(remaining_qty)
                    print(f'------ Position_Id: {position_id} Order_Id: {position_order_id} Buy_Date: {buy_date} Remaining_Qty: {remaining_qty} Carry_Over: {carry_over_qty}')
                
                    # The amount to pull out of next order or update this position with?
                    if (carry_over_qty < 0.0):
                        print(f'4: Processing carry_over_qty: {carry_over_qty}, calculating new carry_over_qty')
                        carry_over_qty = remaining_qty + carry_over_qty

                        # If carry_over_qty is negative it means the remaining_qty on position was 
                        # too small and we need to spread it out over the next positions, which is handled down below
                        if (carry_over_qty > 0.0):
                            print(f'5: carry_over_qty is greater than 0.0: {carry_over_qty}')
                            # Create a new xref using the carry_over_qty
                            insert_position_sales(position_id, position_order_id, sale_id, sale_order_id, remaining_qty - carry_over_qty, cnx)
                            
                            # We need to update the position's remaining_qty
                            update_position(position_id, carry_over_qty, cnx)

                            # Mark as processed
                            mark_sale_as_processed(sale_id, cnx)
                            break
                    else:
                        # -50 = 50 - 100
                        carry_over_qty = remaining_qty - qty
                    
                    print(f'-----  Position_Id: {position_id} Buy_Date: {buy_date} Remaining_Qty: {remaining_qty} Carry_Over: {carry_over_qty}')
                    if (carry_over_qty == 0):
                        print('1: No carry over')
                        # The sales perfectly closes out the position so remaining_qty is 0                    
                        # Update position's remaining_qty to 0
                        update_position(position_id, 0.0, cnx)

                        insert_position_sales(position_id, position_order_id, sale_id, sale_order_id, remaining_qty, cnx)

                        # Mark as processed
                        mark_sale_as_processed(sale_id, cnx)

                        break
                    elif (carry_over_qty < 0):
                        print('2: Carry over into next position')
                        # This means the remaining_qty was too small and we need to look at next sales
                        # Use the remaining_qty on the new xref

                        # Update position's remaining_qty to 0
                        update_position(position_id, 0, cnx)

                        insert_position_sales(position_id, position_order_id, sale_id, sale_order_id, remaining_qty, cnx)
                    else:
                        # carry_over_qty > 0
                        print('3: Carry over > 0, next order will get this one.')

                        # Update position's remaining_qty to carry_over_qty
                        update_position(position_id, carry_over_qty, cnx)

                        insert_position_sales(position_id, position_order_id, sale_id, sale_order_id, qty, cnx)
                        # Mark as processed
                        mark_sale_as_processed(sale_id, cnx)

                        break

                # increment index
                i = i + 1
        
        # Make sure data is committed to the database
        cnx.commit()

        print('Done')

    except mysql.connector.Error as err:
        if err.errno == errorcode.ER_ACCESS_DENIED_ERROR:
            print("Something is wrong with your user name or password")
        elif err.errno == errorcode.ER_BAD_DB_ERROR:
            print("Database does not exist")
        else:
            print(err)
    else:
        if cnx is not None:
            cnx.close()


if __name__ == '__main__':
    main()
